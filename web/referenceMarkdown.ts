// Shared transcripts can contain a writing widget in place of Markdown text.
export function referenceMarkdown(answer: string): string {
  return answer.replace(/\uE212([^\uE212\uE213]*)\uE213/g, (original, payload: string, offset: number) => {
    try {
      const widget = JSON.parse(payload);
      if (widget?.reference?.type !== "client_defined_widget" || widget.sharedWritingBlock?.kind !== "writing") {
        return original;
      }
      const markdown = [widget.fallbackMarkdown, widget.sharedWritingBlock.content]
        .find((value): value is string => typeof value === "string" && value.trim().length > 0);
      if (!markdown) return original;
      const before = offset === 0 || answer.slice(0, offset).endsWith("\n\n") ? "" : "\n\n";
      const end = offset + original.length;
      const after = end === answer.length || answer.startsWith("\n\n", end) ? "" : "\n\n";
      return before + markdown + after;
    } catch {
      return original;
    }
  });
}

// A whole-answer Markdown fence can be previewed without altering the copied source.
export function fencedMarkdown(answer: string): string | null {
  const match = /^\s*(`{3,}|~{3,})(?:markdown|md|gfm)[ \t]*\r?\n([\s\S]*?)\r?\n\1[ \t]*\s*$/i.exec(answer);
  if (!match || !match[2].trim()) return null;
  const closesEarly = match[2].split(/\r?\n/).some(line => {
    const fence = /^ {0,3}(`+|~+)[ \t]*$/.exec(line)?.[1];
    return fence && fence[0] === match[1][0] && fence.length >= match[1].length;
  });
  return closesEarly ? null : match[2];
}

// A soft GFM break can swallow a circle bullet into the preceding list.
// Keep only the display paragraphs separate. Copy, files and history use the original.
export function reportParagraphs(text: string): string {
  if (/^\s*(?:`{3}|~{3})/m.test(text)) return text;
  const lines=text.split("\n");
  const mark=(s:string)=>/^ {0,3}([○□※]|[ㅇ-](?=[ \t]))/.exec(s)?.[1];
  return lines.map((line,i)=>{
    if (line.includes("|")) return line;
    const a=mark(line), b=mark(lines[i+1] ?? "");
    return a && b && !(a==="-" && b==="-") ? line+"\n" : line;
  }).join("\n");
}
