/** 未執行的階段沒有數值；以破折號與「執行後為零筆」區分 */
export function formatCount(value: number | null): string {
  return value === null ? "—" : String(value);
}

export function formatDuration(value: number | null): string {
  return value === null ? "—" : `${value} ms`;
}

export function formatDifference(value: number): string {
  return value > 0 ? `+${value}` : String(value);
}
