import Markdown from "react-markdown";
import gfm from "remark-gfm";
export default function MarkdownBody({ text }: {text: string}) {
  return <div className="markdown" dir="auto">
    <Markdown remarkPlugins={[gfm]} components={{
      img: ({ alt }) => <span>{alt}</span>,
      a: ({href,children}) => <a href={href} target="_blank" rel="noreferrer">{children}</a>,
      table: ({node: _node, ...props}) => <div className="table-view" tabIndex={0} role="region" aria-label="표"><table {...props}/></div>,
    }}>{text}</Markdown>
  </div>;
}
