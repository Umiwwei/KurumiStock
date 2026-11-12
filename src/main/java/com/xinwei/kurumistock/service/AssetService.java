package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.UserAssetMapper;
import com.xinwei.kurumistock.mapper.UserPositionMapper;
import com.xinwei.kurumistock.mapper.UserPositionMapper.OpenHolding;
import com.xinwei.kurumistock.model.UserAsset;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.Objects;

@Service
public class AssetService {

    @Autowired
    private UserAssetMapper userAssetMapper;

    @Autowired
    private UserPositionMapper userPositionMapper;

    @Autowired
    private QuoteService quoteService;

    @Autowired
    private FundsService funds;

    /**
     * 根据用户ID查询资产信息。持仓市值和总资产在读取时按最新价实时计算（见 ADR 0012），
     * 不用表里存的 position_value / total_assets：那两列只在结算时顺带写入，行情变了不会更新。
     * <ul>
     *   <li>持仓市值 = Σ 每只股票的持股数 × 最新价。最新价和成交用的是同一个来源（{@link QuoteService}）。</li>
     *   <li>没有行情的股票按持仓成本计入，不当成 0，免得总资产看起来凭空少了一块。</li>
     *   <li>总资产 = 可用资金 + 挂单冻结的资金 + 持仓市值。</li>
     * </ul>
     *
     * @param userId 用户ID
     * 几条查询放在同一个 REPEATABLE READ 只读事务里，读到的余额和持仓是同一个快照，
     * 不会正好碰上结算提交，读到「钱已扣、持仓还没加」。
     *
     * @return 用户资产信息；没有资产账户时为 null
     */
    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public UserAsset getAssetByUserId(Integer userId) {
        UserAsset asset = userAssetMapper.findByUserId(userId);
        if (asset == null) {
            return null;
        }
        var holdings = userPositionMapper.openHoldings(userId);
        var quotes = quoteService.latestBatch(holdings.stream().map(OpenHolding::symbol).toList());
        BigDecimal positionValue = BigDecimal.ZERO;
        for (OpenHolding holding : holdings) {
            var quote = quotes.get(holding.symbol());
            positionValue = positionValue.add(quote == null
                    ? holding.costValue() : quote.price().multiply(holding.quantity()));
        }
        positionValue = positionValue.setScale(2, RoundingMode.HALF_UP);
        BigDecimal cash = Objects.requireNonNullElse(asset.getAccountBalance(), BigDecimal.ZERO);
        asset.setPositionValue(positionValue);
        BigDecimal frozen = Objects.requireNonNullElse(asset.getFrozenBalance(), BigDecimal.ZERO);
        asset.setTotalAssets(cash.add(frozen).add(positionValue));
        return asset;
    }

    /**
     * 添加资产信息
     *
     * @param userAsset 用户资产信息
     */
    @Transactional
    public void addAsset(UserAsset userAsset) {
        userAssetMapper.insert(userAsset);
        funds.recordOpening(userAsset.getUserId(), userAsset.getAccountBalance());
    }

    /**
     * 更新资产信息
     *
     * @param userAsset 用户资产信息
     */
    @Transactional
    public void updateAsset(UserAsset userAsset) {
        if (userAsset.getUserId() == null || userAsset.getAccountBalance() == null
                || userAsset.getAccountBalance().signum() < 0) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "缺少 userId，或 accountBalance 为空、为负数");
        }
        // 余额走 FundsService，改了多少记一行 adjust 流水；账户不存在时和以前一样什么都不改
        if (funds.adjustTo(userAsset.getUserId(), userAsset.getAccountBalance())) {
            userAssetMapper.updateDerived(userAsset);
        }
    }

    /**
     * 根据用户ID删除资产信息
     *
     * @param userId 用户ID
     */
    @Transactional
    public void deleteAssetByUserId(Integer userId) {
        funds.recordClosing(userId);
        userAssetMapper.deleteByUserId(userId);
    }
}
