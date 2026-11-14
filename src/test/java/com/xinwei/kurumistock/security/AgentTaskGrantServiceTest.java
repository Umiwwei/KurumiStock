package com.xinwei.kurumistock.security;

import com.xinwei.kurumistock.agent.AgentTaskGrantRepository;
import com.xinwei.kurumistock.agent.AgentTaskGrantRepository.GrantState;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;

import java.time.OffsetDateTime;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicLong;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/** 撤销检查的缓存：只会缓存活跃的授权，且无论怎么配置都不超过 5 秒。 */
class AgentTaskGrantServiceTest {
    static final long SECOND = 1_000_000_000L;

    private AgentDelegationService delegations() throws Exception {
        var environment = new MockEnvironment();
        environment.setActiveProfiles("test");
        return new AgentDelegationService("", "", "kurumistock", environment);
    }

    private GrantState grant(UUID id, boolean revoked) {
        return new GrantState(id, 7, "t1", "agent:read", OffsetDateTime.now().plusHours(1), revoked);
    }

    @Test
    void cacheNeverExceedsFiveSecondsEvenIfConfiguredLonger() throws Exception {
        var repo = mock(AgentTaskGrantRepository.class);
        var id = UUID.randomUUID();
        when(repo.find(id)).thenReturn(Optional.of(grant(id, false)));
        var clock = new AtomicLong(0);
        var service = new AgentTaskGrantService(repo, delegations(), 3_600_000, clock::get);

        assertThat(service.isActive(id, 7, "t1")).isTrue();
        clock.addAndGet(4 * SECOND);
        assertThat(service.isActive(id, 7, "t1")).isTrue();
        verify(repo, times(1)).find(id);

        // 这时库里已经被别的实例撤销；5 秒边界之后必须重新查库
        when(repo.find(id)).thenReturn(Optional.of(grant(id, true)));
        clock.addAndGet(SECOND);
        assertThat(service.isActive(id, 7, "t1")).isFalse();
        verify(repo, times(2)).find(id);
    }

    @Test
    void localRevokeClearsTheCacheImmediately() throws Exception {
        var repo = mock(AgentTaskGrantRepository.class);
        var id = UUID.randomUUID();
        when(repo.find(id)).thenReturn(Optional.of(grant(id, false)));
        var service = new AgentTaskGrantService(repo, delegations(), 5_000, new AtomicLong(0)::get);
        assertThat(service.isActive(id, 7, "t1")).isTrue();
        when(repo.find(id)).thenReturn(Optional.of(grant(id, true)));
        service.revoke(id);
        assertThat(service.isActive(id, 7, "t1")).isFalse();
    }

    @Test
    void wrongUserTaskOrMissingGrantIsInactive() throws Exception {
        var repo = mock(AgentTaskGrantRepository.class);
        var id = UUID.randomUUID();
        when(repo.find(id)).thenReturn(Optional.of(grant(id, false)));
        when(repo.find(org.mockito.ArgumentMatchers.argThat(other -> !id.equals(other)))).thenReturn(Optional.empty());
        var service = new AgentTaskGrantService(repo, delegations(), 5_000, new AtomicLong(0)::get);
        assertThat(service.isActive(id, 8, "t1")).isFalse();
        assertThat(service.isActive(id, 7, "other")).isFalse();
        assertThat(service.isActive(UUID.randomUUID(), 7, "t1")).isFalse();
        assertThat(service.isActive(id, 7, "t1")).isTrue();
    }

    @Test
    void delegationWithoutLoginExpiryCannotBeExchanged() throws Exception {
        var repo = mock(AgentTaskGrantRepository.class);
        var service = new AgentTaskGrantService(repo, delegations(), 5_000, new AtomicLong(0)::get);
        // 旧版本签发的委托没有 lexp：没法确定登录寿命，不能换取
        var old = org.springframework.security.oauth2.jwt.Jwt.withTokenValue("t").header("alg", "RS256")
                .subject("7").jti("jti-1").claim("scope", "agent:read agent:memory")
                .issuedAt(java.time.Instant.now()).expiresAt(java.time.Instant.now().plusSeconds(300)).build();
        var thrown = org.junit.jupiter.api.Assertions.assertThrows(com.xinwei.kurumistock.agent.AgentApiException.class,
                () -> service.exchange(old, "t1", java.util.EnumSet.of(
                        com.xinwei.kurumistock.agent.AgentTaskGrantModels.GrantScope.read)));
        assertThat(thrown.error()).isEqualTo(com.xinwei.kurumistock.agent.AgentError.UNAUTHENTICATED);
        org.mockito.Mockito.verifyNoInteractions(repo);
    }
}
