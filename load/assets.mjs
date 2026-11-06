export function expectedNumber(name, value) {
  if (value === undefined || String(value).trim() === '' || !Number.isFinite(Number(value))) {
    throw new Error(`${name} 必须是有限数字；请通过 load/run.sh 初始化 fixture`);
  }
  return Number(value);
}

export function assetValuesMatch(body, cash, position) {
  try {
    const data = JSON.parse(body);
    return data !== null && data.accountBalance === cash && data.positionValue === position
      && data.totalAssets === cash + position;
  } catch (_) {
    return false;
  }
}
