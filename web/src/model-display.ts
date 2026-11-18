/** 目录内部的 model:数字 引用只用于路由，页面展示使用可读占位。 */
export function displayModel(value: string | null | undefined): string {
  if (!value) return '—';
  return value.replace(/\bmodel:[1-9][0-9]*\b/g, '所选模型');
}
