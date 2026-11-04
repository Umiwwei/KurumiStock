package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.jooq.tables.records.PendingOrdersRecord;
import com.xinwei.kurumistock.jooq.tables.records.TradeRecordsRecord;
import com.xinwei.kurumistock.jooq.tables.records.UserAssetsRecord;
import com.xinwei.kurumistock.jooq.tables.records.UserPickStockRecord;
import org.jooq.DSLContext;
import org.springframework.stereotype.Repository;

import java.math.BigDecimal;
import java.util.List;
import java.util.Optional;

import static com.xinwei.kurumistock.jooq.Tables.PENDING_ORDERS;
import static com.xinwei.kurumistock.jooq.Tables.TRADE_RECORDS;
import static com.xinwei.kurumistock.jooq.Tables.USER_ASSETS;
import static com.xinwei.kurumistock.jooq.Tables.USER_PICK_STOCK;
import static com.xinwei.kurumistock.jooq.Tables.USER_POSITIONS;
import static org.jooq.impl.DSL.lower;
import static org.jooq.impl.DSL.sum;

/** 用户的资金、持仓、成交和自选。每个查询都只按调用方传入的 userId（来自 JWT）过滤。 */
@Repository
public class PortfolioRepository {

    /** 一只股票的持仓合计：数量之和、成本之和（数量 × 买入价）。 */
    public record Holding(String stockNumber, BigDecimal quantity, BigDecimal costValue) {
    }

    private final DSLContext dsl;

    public PortfolioRepository(DSLContext dsl) {
        this.dsl = dsl;
    }

    public Optional<UserAssetsRecord> findAsset(int userId) {
        return dsl.selectFrom(USER_ASSETS).where(USER_ASSETS.USER_ID.eq(userId)).fetchOptional();
    }

    /**
     * 未平仓的持仓，按股票合并。旧交易流程每笔买入插一条记录，状态写的是小写 open，
     * 演示和评测数据里是大写 OPEN，所以不区分大小写。
     */
    public List<Holding> openHoldings(int userId) {
        var p = USER_POSITIONS;
        var quantity = sum(p.QUANTITY);
        var costValue = sum(p.QUANTITY.mul(p.ENTRY_PRICE));
        return dsl.select(p.SYMBOL, quantity, costValue)
                .from(p)
                .where(p.USER_ID.eq(userId))
                .and(lower(p.STATUS).eq("open"))
                .and(p.QUANTITY.gt(BigDecimal.ZERO))
                .groupBy(p.SYMBOL)
                .orderBy(p.SYMBOL)
                .fetch(r -> new Holding(r.value1(), r.value2(), r.value3()));
    }

    public List<TradeRecordsRecord> recentTrades(int userId, int limit) {
        return dsl.selectFrom(TRADE_RECORDS)
                .where(TRADE_RECORDS.USER_ID.eq(userId))
                .orderBy(TRADE_RECORDS.TRADE_TIME.desc().nullsLast(), TRADE_RECORDS.TRADE_ID.desc())
                .limit(limit)
                .fetch();
    }

    /** 挂单中的限价单。状态只由 PendingOrderService 写入，一律是小写。 */
    public List<PendingOrdersRecord> openOrders(int userId, int limit) {
        var p = PENDING_ORDERS;
        return dsl.selectFrom(p)
                .where(p.USER_ID.eq(userId).and(p.STATUS.eq("pending")))
                .orderBy(p.CREATE_TIME.desc().nullsLast(), p.PENDING_ORDER_ID.desc())
                .limit(limit)
                .fetch();
    }

    public List<UserPickStockRecord> watchlist(int userId) {
        return dsl.selectFrom(USER_PICK_STOCK)
                .where(USER_PICK_STOCK.USER_ID.eq(userId))
                .orderBy(USER_PICK_STOCK.IMPORTANCE_RATE.desc().nullsLast(), USER_PICK_STOCK.STOCK_NUMBER)
                .fetch();
    }
}
