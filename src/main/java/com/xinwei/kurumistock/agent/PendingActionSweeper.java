package com.xinwei.kurumistock.agent;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

import java.time.Duration;

/**
 * 待确认记录的定时维护。能不能确认不依赖这里：确认时的条件更新自己判断过期（D1），这里只是把状态改对、写审计、清理旧数据。
 * 两个任务都是单条条件语句，多实例同时执行也不会重复处理。
 */
@Component
public class PendingActionSweeper {

    private static final Logger log = LoggerFactory.getLogger(PendingActionSweeper.class);
    /** D13：审计日志和已结束的记录保留 180 天。 */
    static final Duration RETENTION = Duration.ofDays(180);

    private final PendingActionRepository repo;

    public PendingActionSweeper(PendingActionRepository repo) {
        this.repo = repo;
    }

    /** @return 这一轮改成 expired 的条数 */
    @Scheduled(fixedDelayString = "${app.agent.pending-actions.expire-delay-ms:60000}",
            initialDelayString = "${app.agent.pending-actions.expire-delay-ms:60000}")
    @Transactional
    public int expireOverdue() {
        var expired = repo.expireOverdue();
        expired.forEach(action -> repo.audit(action, "expired"));
        return expired.size();
    }

    @Scheduled(fixedDelayString = "${app.agent.pending-actions.purge-delay-ms:86400000}",
            initialDelayString = "${app.agent.pending-actions.purge-delay-ms:86400000}")
    @Transactional
    public void purgeOld() {
        int actions = repo.purgeFinished(RETENTION);
        int audits = repo.purgeAudit(RETENTION);
        if (actions + audits > 0) {
            log.info("清理了 {} 条待确认记录、{} 条审计日志", actions, audits);
        }
    }
}
