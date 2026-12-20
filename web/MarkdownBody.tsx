import { literalMarkdown } from "./literalMarkdown";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
export default function MarkdownBody({ text }: {text: string}) {
  const source=literalMarkdown(text);
  return <div className="markdown" dir="auto">
    <Markdown remarkPlugins={[gfm]} components={{
      li: ({node, ...props})=>{
        const offset=node?.position?.start.offset;
        const number=offset===undefined ? undefined : source.slice(offset,offset+11).match(/^(\d{1,9})[.)]\s/);
        return <li {...props} value={number ? Number(number[1]) : undefined}/>;
      },
      img: ({ alt }) => <span>{alt}</span>,
      a: ({href,children}) => <a href={href} target="_blank" rel="noreferrer">{children}</a>,
      table: ({node: _node, ...props}) => <div className="table-view" tabIndex={0} role="region" aria-label="표"><table {...props}/></div>,
    }}>{source}</Markdown>
  </div>;
}
