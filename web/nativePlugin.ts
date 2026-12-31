// Only this host-defined pair can open the file chooser. No dynamic imports,
// URLs, package permissions or executable strings come from the marketplace.
export type NativePlugin = {
  id:string; operation:string; version:string; installed:boolean; name:string;
  short?:string; description:string; tags:string[]; author:string;
};
export const compilation = (entry:{id:string;operation?:string|null}) =>
  entry.id==="weekly-compilation" && entry.operation==="compile-hwpx";
