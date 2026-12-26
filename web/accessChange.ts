// Broadcast only an invalidation signal. Each tab rechecks its own grants.
export function accessChanged(){
  window.dispatchEvent(new Event("galpi-access-change"));
  try{localStorage.setItem("galpi-access-change",String(Date.now()));}
  catch{/* Restricted storage: refresh on visibility changes and focus. */}
}
