// Per-tab binding; never stored in localStorage or accepted as a bearer credential.
let binding:string|null=null;
export function bindWorkspace(value:string|null){binding=value}
export function workspaceFetch(path:string,options?:RequestInit){
 const headers=new Headers(options?.headers);if(binding&&!headers.has('X-DocIntel-Workspace'))headers.set('X-DocIntel-Workspace',binding);
 return fetch(path,{...options,headers,cache:'no-store',credentials:'same-origin'});
}

export function forWorkspace(workspace:string){return (path:string,options?:RequestInit)=>{const headers=new Headers(options?.headers);headers.set('X-DocIntel-Workspace',workspace);return workspaceFetch(path,{...options,headers})}}
