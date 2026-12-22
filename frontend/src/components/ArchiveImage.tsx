import { useEffect, useState, type ImgHTMLAttributes } from "react";
import { workspaceFetch } from "../lib/api";

// Never put a session token into an image URL or the browser cache.
export function ArchiveImage({src,...props}:ImgHTMLAttributes<HTMLImageElement>) {
  const [image,setImage]=useState<{key:string;url:string}>();
  const protectedImage=src?.startsWith("/api/");
  useEffect(()=>{
    if(!src||!protectedImage)return;
    const controller=new AbortController();
    let url:string|undefined;
    void workspaceFetch(src,{signal:controller.signal}).then(async r=>{
      if(!r.ok)return;
      const blob=await r.blob();
      if(controller.signal.aborted)return;
      url=URL.createObjectURL(blob);
      setImage({key:src,url});
    }).catch(()=>{ /* retain the alt text */ });
    return ()=>{controller.abort();if(url)URL.revokeObjectURL(url);};
  },[src,protectedImage]);
  return <img {...props} src={protectedImage?(image?.key===src?image?.url:undefined):src}/>;
}
