package com.xinwei.kurumistock.service;

import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * 定时对账：余额列和资金流水合计不一致的账户数，写进指标 {@code kurumi.funds.reconcile.mismatches}，
 * 不为 0 时记 ERROR 日志。正常情况下一直是 0；不是 0 说明有代码绕过 {@link FundsService} 改了余额，
 * 或者有人直接改了库。
 * <p>
 * 只报告，不修复：哪边是对的要人来判断。还没跑过第一轮时指标是 -1，和「对得上」区分开。
 */
@Component
@Slf4j
public class FundsReconciler {

    static final String METRIC = "kurumi.funds.reconcile.mismatches";
    /** 日志里最多列出多少个账户，免得一次事故刷出几千行。 */
    private static final int LOG_LIMIT = 20;

    private final FundsService funds;
    private final AtomicInteger mismatches = new AtomicInteger(-1);

    public FundsReconciler(FundsService funds, ObjectProvider<MeterRegistry> meterRegistry) {
        this.funds = funds;
        MeterRegistry registry = meterRegistry.getIfAvailable();
        if (registry != null) {
            Gauge.builder(METRIC, mismatches, AtomicInteger::get)
                    .description("余额和资金流水对不上的账户数；-1 表示还没对过账")
                    .register(registry);
        }
    }

    /** @return 对不上的账户数 */
    @Scheduled(fixedDelayString = "${app.trading.reconcile-delay-ms:300000}",
            initialDelayString = "${app.trading.reconcile-delay-ms:300000}")
    public int run() {
        List<FundsService.Mismatch> found = funds.reconcile();
        mismatches.set(found.size());
        if (!found.isEmpty()) {
            log.error("资金对账：{} 个账户的余额和流水对不上，前 {} 个：{}", found.size(),
                    Math.min(found.size(), LOG_LIMIT), found.stream().limit(LOG_LIMIT).toList());
        }
        return found.size();
    }
}
