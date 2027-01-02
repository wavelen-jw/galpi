type Connection=EventTarget & {saveData?:boolean;effectiveType?:string};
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

// A long round trip can result in a 3g estimate even on a fast link.
// Sample only the entry module already transferred on this page. A cached
// response, revalidation or short burst is not evidence of spare bandwidth.
function fastEntryTransfer(){
  const src=document.querySelector<HTMLScriptElement>('script[type="module"][src]:not([async])')?.src;
  if(!src || new URL(src).origin!==location.origin)return false;
  const entry=performance.getEntriesByName(src,"resource")[0] as PerformanceResourceTiming|undefined;
  if(!entry || entry.encodedBodySize<128*1024 || entry.transferSize<entry.encodedBodySize ||
      !entry.responseStart || performance.now()-entry.responseEnd>60000)return false;
  const ms=entry.responseEnd-entry.responseStart;
  return ms>0 && entry.encodedBodySize*8 >= ms*4000; // At least 4 Mbit/s.
}

export function networkHint(){
  return (navigator as Device).connection;
}

export function canIdleLive(){
  const device=navigator as Device;
  if(!canPrepareEditor() || (device.hardwareConcurrency||4)<4 ||
     !matchMedia("(min-width:1101px)").matches)return false;
  const type=networkHint()?.effectiveType;
  if(type==="3g")return canWarmInParallel() && fastEntryTransfer();
  return type!=="2g" && type!=="slow-2g";
}

// The two frame routes can share the SDK's verified bytes only with the
// matching kit and storage partition. The SDK owns both the lock and cache.
export function canWarmInParallel(){
  try{
    return __ONEDIT_SHARED_CORE__ && !!navigator.locks?.request && !!window.indexedDB;
  }catch{return false;}
}
