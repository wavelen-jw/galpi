import {useState} from "react";
import type {PluginItem, Version} from "./PluginLibrary";
import {permissionHelp, pluginPermissions} from "./pluginPermissions";
import {Icon} from "./ui";
import {EditionCompatibility} from "./PluginCompatibility";

export const kinds = {html:"HTML",zip:"ZIP",url:"내부 서비스"};
export const expanded = (before:string[],after:string[])=>after.some(p=>!before.includes(p));
const labels = (keys:string[])=>keys.map(p=>pluginPermissions[p]??p).join(", ");

export function PermissionDiff({before,after,checked,change}:{
  before:string[];after:string[];checked:boolean;change:(yes:boolean)=>void;
}) {
  const added=after.filter(p=>!before.includes(p));
  const removed=before.filter(p=>!after.includes(p));
  const retained=before.filter(p=>after.includes(p));
  return <div className="pl-diff">
    <b><Icon name="shield" size={17}/>권한 변경</b>
    {!added.length&&!removed.length?<small>변경 없음 · {labels(retained)||"모두의 행정AI 연계 권한 없음"}</small>:<>
      {!!retained.length&&<small>유지 · {labels(retained)}</small>}
      {!!removed.length&&<small>해제 · {labels(removed)}</small>}
      {!!added.length&&<>
        <strong>새로 요청하는 권한 {added.length}개</strong>
        <dl className="pl-grants">
          {added.map(p=><div key={p}><dt>{pluginPermissions[p]??p}</dt><dd>{permissionHelp[p]}</dd></div>)}
        </dl>
        <label><input type="checkbox" aria-label="추가 권한 허용" checked={checked}
          onChange={e=>change(e.target.checked)}/>추가 권한 허용</label>
      </>}
    </>}
  </div>;
}

export type VersionChange = {target:number;permissions:string[];confirm:boolean};
export function PluginVersions({account,item,keep,change}:{
  account:string;item:PluginItem;keep:()=>void;change:(action:"switch"|"restore",data:VersionChange)=>void;
}) {
  const [selection,select]=useState(item.versions.find(v=>v.version!==item.version&&!v.blocked)?.version??item.version);
  const [approved,approve]=useState(false);
  const [restoring,restore]=useState(false);
  const target=item.versions.find(v=>v.version===selection);
  if(!target)return <p role="alert">버전 정보를 다시 불러오세요.</p>;
  const extra=expanded(item.permissions,target.permissions);
  const use=(action:"switch"|"restore")=>change(action,{
    target:target.version,permissions:target.permissions,confirm:extra&&approved,
  });
  const edition=(v:Version)=>"v"+v.version+
    (v.version===item.version?" · 설치됨":"")+(v.version===item.latest?" · 최신":"")+(v.blocked?" · 긴급 차단":"")+" · "+
    new Date(v.created*1000).toLocaleDateString("ko-KR",{timeZone:"Asia/Seoul"})+" · "+v.name;
  return <section className="pl-stack">
    <h3>{item.name}</h3>
    <p>현재 v{item.version}이 설치되어 있습니다. 버전을 변경해도 동료의 선택은 유지됩니다.</p>
    <label className="pl-field">버전 선택
      <select aria-label="버전 선택" value={target.version} onChange={e=>{
        select(Number(e.target.value));approve(false);restore(false);
      }}>
        {item.versions.map(v=><option key={v.version} value={v.version}>{edition(v)}</option>)}
      </select>
    </label>
    <div className="pl-edition">
      <b>{target.name} · v{target.version}</b>
      <small>{kinds[target.kind]}{target.url&&" · "+target.url}</small>
      {target.description&&<p className="pl-full-description">{target.description}</p>}
      <b>변경 내용</b>
      <p className="pl-full-description">{target.notes||"등록된 변경 내용이 없습니다."}</p>
      {target.kind==="url"&&<small>내부 서비스는 실행할 때 해당 주소의 현재 내용을 불러옵니다.</small>}
    </div>
    {target.blocked?<div className="pl-danger" role="status">
      <p>긴급 차단된 버전은 실행하거나 복원할 수 없습니다.</p>
      <button className="secondary" onClick={keep}>상세로 돌아가기</button>
    </div>:<>
    <EditionCompatibility account={account} id={item.id} version={target.version}/>
    <PermissionDiff before={item.permissions} after={target.permissions} checked={approved} change={approve}/>
    {target.version!==item.version&&<small>새 버전에서 호환되는 계정 작업과 같은 탭의 임시 작업을 복원할 수 있습니다. 저장본은 버전별로 유지됩니다.
      {(item.kind==="url"||target.kind==="url")&&" 내부 서비스 주소·설정·로그인 계정이 바뀌면 이전 작업에 접근할 수 없습니다. 변경 전 현재 앱에서 저장본을 내려받으세요."}</small>}
    {restoring?<div className="pl-restore">
      <p>v{target.version}을 복사해 새 버전 v{item.latest+1}로 등록합니다. 직접 공유받은 동료는 업데이트를 선택할 수 있습니다. 마켓에는 별도로 게시하세요.</p>
      <div className="pl-actions">
        <button className="secondary" onClick={()=>restore(false)}>취소</button>
        <button className="primary" disabled={extra&&!approved} onClick={()=>use("restore")}>복원 확인</button>
      </div>
    </div>:<div className="pl-actions">
      {item.owned&&target.version!==item.latest&&<button className="pl-link" onClick={()=>restore(true)}>이전 버전 복원</button>}
      <button className="secondary" onClick={keep}>{item.blocked?"상세로 돌아가기":"현재 버전 유지"}</button>
      {target.version!==item.version&&<button className="primary" disabled={extra&&!approved} onClick={()=>use("switch")}>이 버전 사용</button>}
    </div>}
    </>}
  </section>;
}
