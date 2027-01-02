// Only tab-scoped inputs for this member. Receipts, guests, encrypted opt-in
// drafts, saved templates and other app storage have separate lifetimes.
const memberPrefix=(account:string)=>"galpi:intake:member:1:"+encodeURIComponent(account)+":";
export function tabKey(scope:string,account?:string){
  return account?memberPrefix(account)+scope:scope;
}
export function clearFormTab(account?:string|null){
  if(!account)return;
  try{
    const prefix=memberPrefix(account);
    for(const key of Object.keys(sessionStorage))
      if(key.startsWith(prefix)&&/^galpi:intake:draft:1:[0-9a-f]{64}$/.test(key.slice(prefix.length)))
        sessionStorage.removeItem(key);
  }catch{/* A storage restriction must never prevent sign-out. */}
}
