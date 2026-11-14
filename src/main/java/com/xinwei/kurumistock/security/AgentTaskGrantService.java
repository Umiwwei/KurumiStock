package com.xinwei.kurumistock.security;

import com.xinwei.kurumistock.agent.AgentApiException;
import com.xinwei.kurumistock.agent.AgentError;
import com.xinwei.kurumistock.agent.AgentTaskGrantModels.GrantScope;
import com.xinwei.kurumistock.agent.AgentTaskGrantModels.TaskGrant;
import com.xinwei.kurumistock.agent.AgentTaskGrantRepository;
import com.xinwei.kurumistock.agent.AgentTaskGrantRepository.GrantState;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.stereotype.Service;

import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.Arrays;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.LongSupplier;
import java.util.stream.Collectors;

/**
 * 任务级授权（ADR 0029 第 2 条）：换取、续签、撤销，以及任务令牌每次请求时的撤销检查。
 * <p>
 * 撤销检查按主键查询，结果最多缓存 {@link #MAX_CACHE_MS} 毫秒：撤销最迟 5 秒后对所有内部接口生效，
 * 这是硬要求，配置项只能把缓存调得更短，不能更长。本实例上发生的撤销会立刻清掉缓存。
 */
@Service
public class AgentTaskGrantService {

    private static final Logger log = LoggerFactory.getLogger(AgentTaskGrantService.class);
    public static final long MAX_CACHE_MS = 5_000;
    private static final int MAX_CACHE_ENTRIES = 10_000;

    private record Cached(GrantState state, long loadedNanos) {
    }

    private final AgentTaskGrantRepository repo;
    private final AgentDelegationService delegations;
    private final long cacheNanos;
    private final LongSupplier nanoClock;
    private final ConcurrentHashMap<UUID, Cached> cache = new ConcurrentHashMap<>();

    @Autowired
    public AgentTaskGrantService(AgentTaskGrantRepository repo, AgentDelegationService delegations,
                                 @Value("${app.agent.task-grants.cache-ms:5000}") long cacheMs) {
        this(repo, delegations, cacheMs, System::nanoTime);
    }

    AgentTaskGrantService(AgentTaskGrantRepository repo, AgentDelegationService delegations, long cacheMs,
                          LongSupplier nanoClock) {
        this.repo = repo;
        this.delegations = delegations;
        this.cacheNanos = Math.max(0, Math.min(cacheMs, MAX_CACHE_MS)) * 1_000_000L;
        this.nanoClock = nanoClock;
    }

    /**
     * 用委托换取授权和第一枚任务令牌。同一个 jti、同一个任务、同样的 scope 重复换取返回同一条授权（新令牌）；
     * 同一个 jti 换给另一个任务或另一组 scope 返回 409；授权已被撤销返回 409，要用新的委托。
     */
    public TaskGrant exchange(Jwt delegation, String taskId, Set<GrantScope> requested) {
        Set<String> delegated = scopesOf(delegation);
        Set<String> wanted = requested.stream().map(GrantScope::authority).collect(Collectors.toCollection(TreeSet::new));
        if (!wanted.contains("agent:read") || !AgentDelegationService.TASK_SCOPES.containsAll(wanted)
                || !delegated.containsAll(wanted)) {
            throw new AgentApiException(AgentError.FORBIDDEN, "请求的 scope 超出委托范围，或没有包含 read");
        }
        Object lexp = delegation.getClaim("lexp");
        String jti = delegation.getId();
        if (!(lexp instanceof Number seconds) || jti == null || jti.isBlank()) {
            // 缺 lexp 的是旧版本签发的委托：没法确定登录寿命，不能换取
            throw new AgentApiException(AgentError.UNAUTHENTICATED, "委托缺少 lexp 或 jti");
        }
        Instant notAfter = Instant.ofEpochSecond(seconds.longValue());
        if (!notAfter.isAfter(Instant.now())) {
            throw new AgentApiException(AgentError.UNAUTHENTICATED, "登录已过期");
        }
        int userId = Integer.parseInt(delegation.getSubject());
        String scopes = String.join(" ", wanted);
        GrantState grant = repo.insertOrGet(userId, taskId, jti, scopes, utc(notAfter));
        if (grant.userId() != userId || !grant.taskId().equals(taskId) || !grant.scopes().equals(scopes)) {
            throw new AgentApiException(AgentError.TASK_GRANT_CONFLICT, null);
        }
        if (grant.revoked()) {
            throw new AgentApiException(AgentError.TASK_GRANT_REVOKED, null);
        }
        return token(grant);
    }

    /** 续签：凭 grant_id。授权已撤销、已过期或不存在统一返回 401（task_grant_inactive），不区分原因。 */
    public TaskGrant renew(UUID grantId) {
        // 续签直接查库，不走缓存：撤销之后不能再签出新令牌
        GrantState grant = repo.find(grantId).filter(this::active)
                .orElseThrow(() -> new AgentApiException(AgentError.TASK_GRANT_INACTIVE, null));
        return token(grant);
    }

    /** 幂等：授权不存在或已撤销也成功，不让调用方借响应探测授权是否存在。 */
    public void revoke(UUID grantId) {
        repo.revoke(grantId);
        cache.remove(grantId);
    }

    /** 账号停用、管理员强制下线、以及将来登录失效机制（改密、登出）的挂钩：撤销这个用户的全部授权。 */
    public int revokeAllForUser(int userId) {
        int revoked = repo.revokeAllForUser(userId);
        cache.entrySet().removeIf(entry -> entry.getValue().state().userId() == userId);
        return revoked;
    }

    /** 任务令牌每次请求时的检查：授权存在、属于这个用户和任务、没撤销、没过期。最多缓存 5 秒。 */
    public boolean isActive(UUID grantId, int userId, String taskId) {
        long now = nanoClock.getAsLong();
        Cached cached = cache.get(grantId);
        GrantState state;
        if (cached != null && now - cached.loadedNanos() < cacheNanos) {
            state = cached.state();
        } else {
            state = repo.find(grantId).orElse(null);
            if (state == null || state.revoked()) {
                cache.remove(grantId);
            } else {
                if (cache.size() >= MAX_CACHE_ENTRIES) {
                    cache.clear();
                }
                cache.put(grantId, new Cached(state, now));
            }
        }
        return state != null && state.userId() == userId && state.taskId().equals(taskId) && active(state);
    }

    @Scheduled(fixedDelayString = "${app.agent.task-grants.purge-delay-ms:60000}",
            initialDelayString = "${app.agent.task-grants.purge-delay-ms:60000}")
    public void purgeExpired() {
        int removed = repo.deleteExpired();
        if (removed > 0) {
            log.info("清理了 {} 条到期的任务授权", removed);
        }
        cache.entrySet().removeIf(entry -> !active(entry.getValue().state()));
    }

    private boolean active(GrantState grant) {
        return !grant.revoked() && grant.notAfter().toInstant().isAfter(Instant.now());
    }

    private TaskGrant token(GrantState grant) {
        Set<String> scopes = Set.copyOf(Arrays.asList(grant.scopes().split(" ")));
        var token = delegations.issueTask(grant.userId(), grant.taskId(), grant.grantId(), scopes,
                grant.notAfter().toInstant());
        return new TaskGrant(grant.grantId().toString(), token.token(), token.expiresAt().getEpochSecond(),
                grant.notAfter().toInstant().getEpochSecond());
    }

    private static Set<String> scopesOf(Jwt jwt) {
        String scope = jwt.getClaimAsString("scope");
        List<String> parts = scope == null ? List.of() : Arrays.asList(scope.split("\\s+"));
        return Set.copyOf(parts);
    }

    private static OffsetDateTime utc(Instant instant) {
        return instant.atOffset(ZoneOffset.UTC);
    }
}
