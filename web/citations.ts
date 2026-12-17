// Limit inclusive ranges before expanding them. Keep the original Markdown intact.
export function citedNumbers(answer: string, available = Number.MAX_SAFE_INTEGER): Set<number> {
  const numbers = new Set<number>();
  for (const match of answer.matchAll(/\[([^\[\]\n]{1,256})\]/g)) {
    const group: number[] = [];
    for (const part of match[1].split(/[,，]/)) {
      const range = /^\s*S(\d+)(?:\s*[-–—]\s*S(\d+))?\s*$/.exec(part);
      if (!range) { group.length = 0; break; }
      const start = Number(range[1]), end = Number(range[2] ?? range[1]);
      if (!Number.isSafeInteger(end) || start < 1 || end > available || end < start || end - start >= 32 || group.length + end - start + 1 > 64) {
        group.length = 0; break;
      }
      for (let n = start; n <= end; n++) group.push(n);
    }
    for (const n of group) numbers.add(n);
  }
  return numbers;
}
