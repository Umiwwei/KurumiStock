package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.UserAssetMapper;
import com.xinwei.kurumistock.mapper.UserPositionMapper;
import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.model.UserPosition;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDateTime;

import static org.springframework.http.HttpStatus.BAD_REQUEST;

/**
 * 按成交价结算一笔成交：买入扣款、加持仓，卖出减持仓、加款。持仓成本和余额变动用的是同一个成交价。
 * <p>
 * 余额和持仓都用带条件的单条 UPDATE 修改：并发成交不会把余额扣成负数，也不会卖出不存在的持仓。
 * 余额只通过 {@link FundsService} 修改，每次变动都有一行资金流水。
 * 买卖都先锁资产行、再动持仓，同一用户的结算排队执行，加锁顺序一致，不会互相死锁。
 * 动持仓前先把同一股票的多行持仓合并成一行，扣减和加权成本都按合计数量算。
 * 返回值不是 {@link Result#OK} 时余额和持仓数量都没有变，但多行持仓可能已经合并（总数量和加权成本不变）。
 * 前置条件：必须在事务里调用（{@code MANDATORY}，没有事务直接报错），拿到非 OK 结果时调用方必须回滚当前事务，
 * 否则合并会残留。现有两个调用方都这样做：市价单抛异常，撮合在单张挂单的嵌套事务里 setRollbackOnly。
 */
@Service
public class SettlementService {

    public enum Result { OK, NO_ACCOUNT, INSUFFICIENT_BALANCE, INSUFFICIENT_POSITION }

    private final UserAssetMapper userAssetMapper;
    private final UserPositionMapper userPositionMapper;
    private final FundsService funds;

    public SettlementService(UserAssetMapper userAssetMapper, UserPositionMapper userPositionMapper,
                             FundsService funds) {
        this.userAssetMapper = userAssetMapper;
        this.userPositionMapper = userPositionMapper;
        this.funds = funds;
    }

    /** 成交金额，和余额一样保留 2 位小数。 */
    public static BigDecimal amount(BigDecimal price, BigDecimal quantity) {
        return price.multiply(quantity).setScale(2, RoundingMode.HALF_UP);
    }

    /**
     * @throws IllegalArgumentException 方向为空、数量或价格不是正数。调用方应在这之前校验；这里再拦一次，
     *                                  因为负数数量会让买入加钱、卖出加持仓
     */
    @Transactional(propagation = Propagation.MANDATORY)
    public Result settle(int userId, String symbol, Side side, BigDecimal quantity, BigDecimal price) {
        return settle(userId, symbol, side, quantity, price, null, null);
    }

    /**
     * @param pendingOrderId 挂单成交时是挂单 ID，记进资金流水；市价单为空
     * @param frozenAmount   这张买单下单时冻结的金额：先解冻，再按成交价扣款，差额留在可用余额里。
     *                       成交价不高于限价，所以解冻的钱一定够扣。没有冻结（市价单、卖单、旧挂单）时为空
     */
    @Transactional(propagation = Propagation.MANDATORY)
    public Result settle(int userId, String symbol, Side side, BigDecimal quantity, BigDecimal price,
                         Integer pendingOrderId, BigDecimal frozenAmount) {
        if (side == null || quantity == null || quantity.signum() <= 0 || price == null || price.signum() <= 0) {
            throw new IllegalArgumentException("结算参数不合法：side=" + side + ", quantity=" + quantity + ", price=" + price);
        }
        BigDecimal amount = amount(price, quantity);
        if (side == Side.BUY) {
            if (frozenAmount != null && !funds.unfreeze(userId, frozenAmount, symbol, pendingOrderId)) {
                if (userAssetMapper.findByUserId(userId) == null) {
                    return Result.NO_ACCOUNT;
                }
                // 挂单记着冻结了这笔钱，账户上却没有：账已经不平，不能继续成交
                throw new IllegalStateException("解冻失败：用户 " + userId + "、挂单 " + pendingOrderId);
            }
            if (!funds.debit(userId, amount, symbol, pendingOrderId)) {
                if (frozenAmount != null) {
                    // 已经解冻过了：这时返回失败码，回滚就全靠调用方记得。成交价不高于限价时不会走到这里，
                    // 走到了说明冻结金额或余额已经不对，抛异常让事务回滚
                    throw new IllegalStateException("解冻后扣款失败：用户 " + userId + "、挂单 " + pendingOrderId
                            + "，冻结 " + frozenAmount + "，应扣 " + amount);
                }
                return userAssetMapper.findByUserId(userId) == null ? Result.NO_ACCOUNT : Result.INSUFFICIENT_BALANCE;
            }
            userPositionMapper.mergePositions(userId, symbol);
            if (userPositionMapper.addToPosition(userId, symbol, quantity, price) == 0) {
                userPositionMapper.insertPosition(new UserPosition(null, userId, symbol, quantity, price, LocalDateTime.now(), "open"));
            }
        } else {
            if (userAssetMapper.lockByUserId(userId) == null) {
                return Result.NO_ACCOUNT;
            }
            userPositionMapper.mergePositions(userId, symbol);
            if (userPositionMapper.reducePosition(userId, symbol, quantity) == 0) {
                return Result.INSUFFICIENT_POSITION;
            }
            userPositionMapper.deleteEmptyPositions(userId, symbol);
            if (!funds.credit(userId, amount, symbol, pendingOrderId)) {
                // 资产行已经锁住、金额为正，不应该发生；抛异常让整笔结算回滚
                throw new IllegalStateException("卖出入账失败：用户 " + userId);
            }
        }
        return Result.OK;
    }

    /** buy / sell（不区分大小写），其他值 400。 */
    public static Side parseSide(String side) {
        if ("buy".equalsIgnoreCase(side)) {
            return Side.BUY;
        }
        if ("sell".equalsIgnoreCase(side)) {
            return Side.SELL;
        }
        throw new ResponseStatusException(BAD_REQUEST, "side 只能是 buy 或 sell");
    }

    /** 下单参数的基本校验：股票代码非空，数量为正数且最多 2 位小数（持仓数量列的精度）。不通过时 400。 */
    public static void requireValidOrder(String symbol, BigDecimal quantity) {
        if (symbol == null || symbol.isBlank()) {
            throw new ResponseStatusException(BAD_REQUEST, "缺少股票代码");
        }
        if (quantity == null || quantity.signum() <= 0) {
            throw new ResponseStatusException(BAD_REQUEST, "数量必须大于 0");
        }
        if (quantity.stripTrailingZeros().scale() > 2) {
            throw new ResponseStatusException(BAD_REQUEST, "数量最多 2 位小数");
        }
    }
}
