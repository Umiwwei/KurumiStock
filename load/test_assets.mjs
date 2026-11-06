import assert from 'node:assert/strict';
import test from 'node:test';
import { assetValuesMatch, expectedNumber } from './assets.mjs';

test('缺失、空值和非有限配置应在初始化时失败', () => {
  for (const value of [undefined, '', ' ', 'NaN', 'Infinity', 'wrong']) {
    assert.throws(() => expectedNumber('EXPECTED_CASH', value), /EXPECTED_CASH/);
  }
  assert.equal(expectedNumber('EXPECTED_CASH', '1000000.00'), 1000000);
  assert.equal(expectedNumber('EXPECTED_POSITION_VALUE', '0'), 0);
});

test('现金、市值和总资产都必须与 fixture 一致', () => {
  assert.ok(assetValuesMatch('{"accountBalance":1000,"positionValue":40,"totalAssets":1040}', 1000, 40));
  for (const body of ['broken', 'null', '{}',
    '{"accountBalance":1000,"positionValue":null,"totalAssets":1000}',
    '{"accountBalance":1000,"positionValue":40,"totalAssets":1000}']) {
    assert.equal(assetValuesMatch(body, 1000, 0), false);
  }
});
