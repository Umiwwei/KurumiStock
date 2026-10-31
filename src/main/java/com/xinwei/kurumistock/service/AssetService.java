package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.agent.PortfolioRepository;
import com.xinwei.kurumistock.agent.PortfolioRepository.Holding;
import com.xinwei.kurumistock.mapper.UserAssetMapper;
import com.xinwei.kurumistock.model.UserAsset;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.Objects;

@Service
public class AssetService {

    @Autowired
    private UserAssetMapper userAssetMapper;

    @Autowired
    private PortfolioRepository portfolioRepository;

    @Autowired
    private QuoteService quoteService;

    /**
     * 根据用户ID查询资产信息。持仓市值和总资产在读取时按最新价实时计算（见 ADR 0011），
     * 不用表里存的 position_value / total_assets：那两列只在结算时顺带写入，行情变了不会更新。
     * <ul>
     *   <li>持仓市值 = Σ 每只股票的持股数 × 最新价。最新价和成交用的是同一个来源（{@link QuoteService}）。</li>
     *   <li>没有行情的股票按持仓成本计入，不当成 0，免得总资产看起来凭空少了一块。</li>
     *   <li>总资产 = 可用资金 + 持仓市值。</li>
     * </ul>
     *
     * @param userId 用户ID
     * @return 用户资产信息；没有资产账户时为 null
     */
    public UserAsset getAssetByUserId(Integer userId) {
        UserAsset asset = userAssetMapper.findByUserId(userId);
        if (asset == null) {
            return null;
        }
        BigDecimal positionValue = BigDecimal.ZERO;
        for (Holding holding : portfolioRepository.openHoldings(userId)) {
            positionValue = positionValue.add(quoteService.latest(holding.stockNumber())
                    .map(quote -> quote.price().multiply(holding.quantity()))
                    .orElse(holding.costValue()));
        }
        positionValue = positionValue.setScale(2, RoundingMode.HALF_UP);
        BigDecimal cash = Objects.requireNonNullElse(asset.getAccountBalance(), BigDecimal.ZERO);
        asset.setPositionValue(positionValue);
        asset.setTotalAssets(cash.add(positionValue));
        return asset;
    }

    /**
     * 添加资产信息
     *
     * @param userAsset 用户资产信息
     */
    public void addAsset(UserAsset userAsset) {
        userAssetMapper.insert(userAsset);
    }

    /**
     * 更新资产信息
     *
     * @param userAsset 用户资产信息
     */
    public void updateAsset(UserAsset userAsset) {
        userAssetMapper.update(userAsset);
    }

    /**
     * 根据用户ID删除资产信息
     *
     * @param userId 用户ID
     */
    public void deleteAssetByUserId(Integer userId) {
        userAssetMapper.deleteByUserId(userId);
    }
}