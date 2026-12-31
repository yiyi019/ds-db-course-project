'use strict';

// X 是高分用户 × 物品矩阵。用 Woodbury 恒等式在用户侧求解，
// 不随网页分发原始评分或 1682 × 1682 的预训练系数。
function fitEase(fans, lambda) {
  if (!Number.isFinite(lambda) || lambda <= 0) throw RangeError('EASE 正则项必须为正数');
  const users = new Map();
  const columns = fans.map(group => Int32Array.from(group, u => {
    if (!users.has(u)) users.set(u, users.size);
    return users.get(u);
  }));
  const n = users.size;
  const matrix = () => Array.from({length:n}, () => new Float64Array(n));
  const lower = matrix(), inverse = matrix();
  for (let i=0; i<n; i++) lower[i][i] = lambda;
  for (const column of columns) {
    for (const u of column) for (const v of column) lower[u][v]++;
  }
  // Cholesky 分解 G = LLᵀ。前代得到 T = L⁻¹。
  for (let i=0; i<n; i++) {
    const row = lower[i], t = inverse[i];
    t[i] = 1;
    for (let j=0; j<=i; j++) {
      const other = lower[j];
      let sum = 0;
      for (let k=0; k<j; k++) sum += row[k]*other[k];
      row[j] = j===i ? Math.sqrt(row[j]-sum) : (row[j]-sum)/other[j];
      if (j!==i) {
        const prev = inverse[j], scale = row[j];
        for (let k=0; k<=j; k++) t[k] -= scale*prev[k];
      }
    }
    for (let k=0; k<=i; k++) t[k] /= row[i];
  }
  // 复用内存存放 G⁻¹ = TᵀT，只累加下三角。
  lower.forEach(row => row.fill(0));
  for (let i=0; i<n; i++) {
    const t = inverse[i];
    for (let j=0; j<=i; j++) {
      const row = lower[j], scale = t[j];
      for (let k=0; k<=j; k++) row[k] += scale*t[k];
    }
  }
  for (let i=0; i<n; i++) for (let j=0; j<i; j++) lower[j][i] = lower[i][j];

  // H = XᵀG⁻¹X，非对角 B[i,j] = H[i,j] / (1-H[j,j])。只物化用到的行。
  const denom = columns.map(col => {
    let d = 1;
    for (const u of col) for (const v of col) d -= lower[u][v];
    if (!(d>0)) throw Error('EASE 系数异常');
    return d;
  });
  const cache = new Map();
  return i => {
    if (cache.has(i)) return cache.get(i);
    const projection = new Float64Array(n), result = new Float64Array(columns.length);
    for (const u of columns[i]) {
      const row = lower[u];
      for (let k=0; k<n; k++) projection[k] += row[k];
    }
    for (let j=1; j<columns.length; j++) {
      if (j===i) continue;
      let dot = 0;
      for (const v of columns[j]) dot += projection[v];
      result[j] = dot/denom[j];
    }
    cache.set(i,result);
    return result;
  };
}
