import type { RunMode } from "./types";

export const modes = {
  run: { label: "普通对话", help: "直接提问、修改代码，或在同一段对话里继续追问。" },
  team: { label: "团队调研", help: "适合排查问题、核对实现。成员按分工读附件和代码，负责人复核，证据不足时再查一轮。" },
  fanout: { label: "材料评审", help: "适合审方案、看截图。按不同角度同时评阅现有材料，一轮后汇总意见。" },
} satisfies Record<RunMode, {label: string; help: string}>;

export const modeName = (mode: string) =>
  Object.hasOwn(modes, mode) ? modes[mode as RunMode].label : mode || "未知模式";
