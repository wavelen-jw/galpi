type Connection={saveData?:boolean;effectiveType?:string};
type Device=Navigator & {connection?:Connection;deviceMemory?:number};
type Heap=Performance & {memory?:{usedJSHeapSize:number;jsHeapSizeLimit:number}};

// These optional browser hints never leave the device. They only suppress
// speculation. Opening a document explicitly never needs a resource check.
export function canPrepareEditor(){
  const device=navigator as Device;
  if(device.connection?.saveData || (device.deviceMemory??4)<4)return false;
  const heap=(performance as Heap).memory;
  return !heap?.jsHeapSizeLimit || heap.usedJSHeapSize < heap.jsHeapSizeLimit*0.8;
}

export function canIdleLive(){
  const device=navigator as Device;
  return canPrepareEditor() && (device.hardwareConcurrency||4)>=4 &&
    !/2g|3g/.test(device.connection?.effectiveType??"") && matchMedia("(min-width:961px)").matches;
}

// The two frame routes can share the SDK's verified bytes only with the
// matching kit and storage partition. The SDK owns both the lock and cache.
export function canWarmInParallel(){
  try{
    return __ONEDIT_SHARED_CORE__ && !!navigator.locks?.request && !!window.indexedDB;
  }catch{return false;}
}
