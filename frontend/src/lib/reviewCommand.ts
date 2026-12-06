import type { Intent } from "./imaging";

type ReviewCommand = Intent | "keep" | "explain" | "clarify";

export function reviewCommand(input: string): ReviewCommand {
  const text=input.trim().toLowerCase();
  if(!text || /保存|外发|发送|上传/.test(text))return "clarify";
  if(/解释|依据是什么|为什么|证据/.test(text))return "explain";
  if(/[?？]|还是|是否|不要|别再|别补|别删/.test(text))return "clarify";
  const matches:ReviewCommand[]=[];
  if(/少了|漏了|漏标|少标|缺了|少画|补入|补上|补一块/.test(text))matches.push("add");
  if(/多了|多标|多画|越出|多余|擦掉|删掉|去掉/.test(text))matches.push("remove");
  if(/修边|修补边界|边界偏|边沿偏|边缘偏|边界不对|轮廓偏|调整边界/.test(text))matches.push("reshape");
  if(/保留原样|保持原样|维持原状|保持原状|保留原状|全部拒绝/.test(text))matches.push("keep");
  return matches.length===1?matches[0]:"clarify";
}
