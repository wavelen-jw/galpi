import "./CollectionIssues.css";

export type Issue={location:string;reason:string};

export function Issues({items}:{items:Issue[]}){
  return <ul className="collection-issues" aria-label="보완 위치와 사유">
    {items.map(({location,reason},index)=><li key={index}>
      <b>{location}</b>{reason}
    </li>)}
  </ul>;
}
