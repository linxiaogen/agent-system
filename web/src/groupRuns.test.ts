import { describe, expect, it } from "vitest";

import { dayLabel, filterRuns, groupByDay } from "./groupRuns";
import type { RunSummaryRow } from "./types";

function run(runId: string, updatedAt: string | null): RunSummaryRow {
  return {
    run_id: runId,
    mode: "run",
    task: runId,
    model: null,
    workspace: null,
    events: 1,
    status: "finished",
    updated_at: updatedAt,
  };
}

const NOW = new Date("2026-12-10T15:00:00+08:00");

describe("groupByDay", () => {
  it("分出今天 / 昨天 / 更早", () => {
    const groups = groupByDay(
      [
        run("a", "2026-12-10T09:00:00+08:00"),
        run("b", "2026-12-10T08:00:00+08:00"),
        run("c", "2026-12-09T23:00:00+08:00"),
        run("d", "2026-12-05T10:00:00+08:00"),
      ],
      NOW,
    );

    expect(groups.map((group) => group.label)).toEqual(["今天", "昨天", "12-05"]);
    expect(groups[0]?.runs.map((row) => row.run_id)).toEqual(["a", "b"]);
    expect(groups[1]?.runs.map((row) => row.run_id)).toEqual(["c"]);
  });

  it("保持传入顺序，不重新排序", () => {
    const groups = groupByDay([run("newer", "2026-12-10T14:00:00+08:00"), run("older", "2026-12-10T09:00:00+08:00")], NOW);
    expect(groups[0]?.runs.map((row) => row.run_id)).toEqual(["newer", "older"]);
  });

  it("同一天但跨月也能分对", () => {
    const groups = groupByDay([run("x", "2026-11-30T23:00:00+08:00")], NOW);
    expect(groups[0]?.label).toBe("11-30");
  });

  it("时间缺失或非法时归到「时间未知」", () => {
    const groups = groupByDay([run("a", null), run("b", "not-a-date")], NOW);
    expect(groups).toHaveLength(1);
    expect(groups[0]?.label).toBe("时间未知");
    expect(groups[0]?.runs).toHaveLength(2);
  });

  it("空列表返回空分组", () => {
    expect(groupByDay([], NOW)).toEqual([]);
  });
});

describe("filterRuns", () => {
  const rows = [
    run("a", "2026-12-10T09:00:00+08:00"),
    run("b", "2026-12-10T08:00:00+08:00"),
  ];

  it("去掉归档的", () => {
    expect(filterRuns(rows, ["a"], "").map((row) => row.run_id)).toEqual(["b"]);
  });

  it("按任务描述过滤，不区分大小写", () => {
    const rows2 = [
      { ...run("x", null), task: "Fix the Login bug" },
      { ...run("y", null), task: "写文档" },
    ];
    expect(filterRuns(rows2, [], "login").map((row) => row.run_id)).toEqual(["x"]);
    expect(filterRuns(rows2, [], "文档").map((row) => row.run_id)).toEqual(["y"]);
  });

  it("也能按 run_id 搜", () => {
    expect(filterRuns(rows, [], "a").map((row) => row.run_id)).toEqual(["a"]);
  });

  it("空查询返回全部（除归档）", () => {
    expect(filterRuns(rows, [], "   ")).toHaveLength(2);
  });
});

describe("dayLabel", () => {
  it("给出单条记录属于哪一组（左栏用它决定展开哪一组）", () => {
    expect(dayLabel("2026-12-10T09:00:00+08:00", NOW)).toBe("今天");
    expect(dayLabel("2026-12-09T23:00:00+08:00", NOW)).toBe("昨天");
    expect(dayLabel("2026-12-01T10:00:00+08:00", NOW)).toBe("12-01");
    expect(dayLabel(null, NOW)).toBe("时间未知");
  });
});
