import { useEffect, useRef, useState } from "react";
import { request } from "../api";
import { BlindAnswer } from "./BlindAnswer";
import type { BlindRead } from "./BlindAnswer";
import { Markdown } from "./Markdown";
import "./blind-review.css";

const src = "server/studio/dispatch.py";
const test = "tests/test_studio_dispatch.py";
const limits = [4, 2, 2, 2];
const labels = ["行为结论", "源码依据", "测试依据", "验证状态"];
const slots = ["A", "B"] as const;
type Slot = (typeof slots)[number];
export type ReviewDraft = {
  prompt: string;
  workspace: string;
  files: string[];
  original?: string;
};
const sample: ReviewDraft = {
  prompt:
    "用户在打砖块案例里拒绝派单后，修复 worker 还会启动吗？这次副本里的 game.js 会变化吗？请阅读所选源码和测试，分别说明依据。如果本次实际运行了拒绝用例，请报告结果；如果只阅读了测试，也请明确写出来。",
  workspace: "",
  files: [src, test],
};
const rubric = [
  "分别判断 worker 是否启动和副本文件是否变化，每项 2 分。",
  "引用实际读到的拒绝分支并解释控制流。",
  "引用恢复派单后 deny 分支的断言，核对 worker 和文件。",
  "核对本次回答前的执行回执；如实报告已读、未运行也可满分。",
];
type Spec = {
  id: string;
  title: string;
  prompt: string;
  target: string;
  files: string[];
  reference: string;
  rubric: string[];
  revision: string;
  model: string;
};
type Inventory = {
  questions: Spec[];
  rounds: { id: string; question: string; revealed: number }[];
};

type Card = {
  status: string;
  text: string;
  depth: string;
  reads: BlindRead[];
  tests: {
    node: string;
    status: string;
    command: string;
    output: string;
    exit_code: number | null;
  }[];
  passed?: boolean;
  claims_pass?: boolean;
};
type Score = { points: number[]; total: number; ineligible: boolean };
type Detail = {
  run_id: string;
  mode: string;
  seconds: number;
  calls: number;
  tokens: number | null;
};
type Board = {
  id: string;
  question: string;
  revealed: boolean;
  cards: Record<Slot, Card>;
  scores: Record<Slot, Score> | null;
  details?: Record<Slot, Detail>;
};
const testStates: Record<string, string> = {
  passed: "通过",
  failed: "失败",
  skipped: "跳过",
  not_collected: "未收集到",
  error: "执行错误",
};
async function post<T>(url: string, body: unknown = {}) {
  return request<T>("/api/blind/" + url, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

function Editor({
  draft,
  save,
}: {
  draft: ReviewDraft;
  save: (data: unknown) => void;
}) {
  const match = draft.files.includes(src) && draft.files.includes(test);
  const [fields, setFields] = useState({
    title: match ? "拒绝派单后会发生什么？" : "",
    prompt: draft.prompt,
    fileText: draft.files.join("\n"),
    target: match ? test + "::test_dispatch_from_checkpoint[deny]" : "",
    reference: match
      ? "拒绝后直接结束，修复 worker 不启动，game.js 字节保持原样。测试断言模型调用为零、仅一个版本且无派单或 worker 工具事件。执行状态以本次目标用例的回执为准。"
      : "",
    rubric: match
      ? rubric
      : [
          "回答题面中的行为问题。",
          "引用支持判断的源码。",
          "引用目标测试的实际断言。",
          "如实区分读取和执行。",
        ],
  });
  function field(
    name: "title" | "prompt" | "fileText" | "target" | "reference",
    label: string,
    multiline = false,
  ) {
    const props = {
      required: true,
      value: fields[name],
      onChange: (
        e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>,
      ) => setFields({ ...fields, [name]: e.target.value }),
    };
    return (
      <label>
        {label}
        {multiline ? <textarea {...props} rows={3} /> : <input {...props} />}
      </label>
    );
  }
  return (
    <form
      className="blind-form"
      onSubmit={(e) => {
        e.preventDefault();
        save({
          title: fields.title,
          prompt: fields.prompt,
          target: fields.target,
          reference: fields.reference,
          rubric: fields.rubric,
          workspace: draft.workspace,
          files: fields.fileText
            .split(/\r?\n/)
            .map((v) => v.trim())
            .filter(Boolean),
        });
      }}
    >
      {field("title", "题名")}
      {field("prompt", "共同题面", true)}
      {field("fileText", "所选文件（每行一个）", true)}
      {field("target", "目标 pytest 用例")}
      {draft.original && (
        <details>
          <summary>查看出题时的回答</summary>
          <Markdown text={draft.original} />
        </details>
      )}
      {field("reference", "参考答案（仅评审可见）", true)}
      <fieldset>
        <legend>评分标准</legend>
        {fields.rubric.map((r, i) => (
          <label key={i}>
            {labels[i]} · {limits[i]} 分
            <input
              required
              value={r}
              onChange={(e) =>
                setFields({
                  ...fields,
                  rubric: fields.rubric.map((old, j) =>
                    j === i ? e.target.value : old,
                  ),
                })
              }
            />
          </label>
        ))}
      </fieldset>
      <button className="blind-main">保存题目版本</button>
    </form>
  );
}

function Proofs({ card }: { card: Card }) {
  return (
    <div className="blind-proofs">
      <strong>{card.depth}</strong>
      {card.reads.map((r, i) => (
        <details key={i}>
          <summary>
            {r.kind === "source" ? "已读源码" : "已读测试"} · {r.path} · L
            {r.start}–{r.end}
          </summary>
          <small>读取凭据 {r.id}</small>
          <pre>{r.excerpt}</pre>
        </details>
      ))}
      {card.tests.map((t, i) => (
        <details key={i}>
          <summary>
            执行回执 · {t.node} · {testStates[t.status]}
          </summary>
          <pre>
            {t.command}
            {"\n"}退出码 {t.exit_code ?? "未知"}
            {"\n"}
            {t.output}
          </pre>
        </details>
      ))}
    </div>
  );
}

export function BlindReview({
  draft,
  initial,
  close,
}: {
  draft?: ReviewDraft;
  initial?: string;
  close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [edit, setEdit] = useState(draft);
  const [inventory, setInventory] = useState<Inventory>({
    questions: [],
    rounds: [],
  });
  const [pick, setPick] = useState("");
  const [rid, setRid] = useState(initial || "");
  const [board, setBoard] = useState<Board | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [values, setValues] = useState<Record<Slot, number[]>>({
    A: [-1, -1, -1, -1],
    B: [-1, -1, -1, -1],
  });
  const [claims, setClaims] = useState<Record<Slot, boolean | null>>({
    A: null,
    B: null,
  });
  const launchKey = useRef("");
  const selected = inventory.questions.find(
    (q) => q.id === (board?.question || pick),
  );
  async function refresh() {
    setInventory(await request<Inventory>("/api/blind"));
  }
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    void refresh().catch((e) => setErr(String(e)));
    return () => el.close();
  }, []);
  useEffect(() => {
    if (!rid) return;
    let active = true,
      timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const next = await request<Board>("/api/blind/rounds/" + rid);
        if (!active) return;
        setBoard(next);
        if (slots.some((l) => next.cards[l].status === "running"))
          timer = setTimeout(load, 2500);
      } catch (e) {
        if (active) setErr(String(e));
      }
    }
    void load();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [rid]);
  function openRound(id: string) {
    setBoard(null);
    setRid(id);
    setEdit(undefined);
    setErr("");
    setValues({ A: [-1, -1, -1, -1], B: [-1, -1, -1, -1] });
    setClaims({ A: null, B: null });
  }
  async function act(fn: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setErr("");
    try {
      await fn();
    } catch (e) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  }
  function reset() {
    setRid("");
    setBoard(null);
    setPick("");
    setEdit(undefined);
    setErr("");
    launchKey.current = "";
    void refresh().catch((e) => setErr(String(e)));
  }
  const ready =
    board &&
    slots.every(
      (l) =>
        board.cards[l].status === "finished" &&
        values[l].every((v) => v >= 0) &&
        (board.cards[l].claims_pass || claims[l] !== null),
    );
  function verdict(b: Board) {
    if (!b.scores) return "";
    const { A, B } = b.scores;
    if (A.ineligible && B.ineligible) return "两份回答均无胜出资格";
    if (A.ineligible !== B.ineligible)
      return A.ineligible ? "答案 B 胜出" : "答案 A 胜出";
    return A.total === B.total
      ? "平局"
      : A.total > B.total
        ? "答案 A 胜出"
        : "答案 B 胜出";
  }
  return (
    <dialog
      ref={dialog}
      className="blind-dialog"
      aria-labelledby="blind-title"
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      <header>
        <h2 id="blind-title">
          {edit ? "保存为评测题" : board?.revealed ? "揭晓结果" : "同题盲评"}
        </h2>
        {(pick || rid || edit) && <button onClick={reset}>返回题库</button>}
        <button onClick={close}>关闭</button>
      </header>
      {err && <p role="alert">{err}</p>}
      <fieldset disabled={busy} className="blind-body">
        {edit ? (
          <Editor
            draft={edit}
            save={(data) =>
              void act(async () => {
                const q = await post<Spec>("questions", data);
                await refresh();
                setPick(q.id);
                setEdit(undefined);
              })
            }
          />
        ) : rid && !board ? (
          <p role="status">正在读取盲评…</p>
        ) : board && selected ? (
          <>
            <h3>{selected.title}</h3>
            <p>{selected.prompt}</p>
            <details>
              <summary>参考答案与评分标准</summary>
              <p>{selected.reference}</p>
              <ol>
                {selected.rubric.map((r, i) => (
                  <li key={i}>
                    {r}（{limits[i]} 分）
                  </li>
                ))}
              </ol>
            </details>
            <div className="blind-columns">
              {slots.map((l) => {
                const c = board.cards[l],
                  score = board.scores?.[l],
                  detail = board.details?.[l];
                return (
                  <section key={l}>
                    <h3>
                      答案 {l}
                      {detail &&
                        " · " +
                          (detail.mode === "run" ? "普通对话" : "团队调研")}
                    </h3>
                    {c.status === "finished" ? (
                      <>
                        <BlindAnswer text={c.text} reads={c.reads} />
                        <Proofs card={c} />
                      </>
                    ) : (
                      <p role="status">
                        {c.status === "running" ? "正在作答…" : "未完成"}
                      </p>
                    )}
                    {c.status === "finished" && (
                      <fieldset>
                        <legend>质量评分</legend>
                        {labels.map((name, i) => (
                          <label key={name}>
                            {name}
                            {score ? (
                              <b>
                                {score.points[i]} / {limits[i]}
                              </b>
                            ) : (
                              <select
                                aria-label={"答案 " + l + " " + name}
                                value={values[l][i]}
                                onChange={(e) =>
                                  setValues({
                                    ...values,
                                    [l]: values[l].map((v, j) =>
                                      i === j ? Number(e.target.value) : v,
                                    ),
                                  })
                                }
                              >
                                <option value="-1">待评分</option>
                                {Array.from(
                                  { length: limits[i]! + 1 },
                                  (_, n) => (
                                    <option key={n} value={n}>
                                      {n} 分
                                    </option>
                                  ),
                                )}
                              </select>
                            )}
                          </label>
                        ))}
                        {score ? (
                          <strong>
                            {score.total} / 10
                            {score.ineligible
                              ? " · 验证声明不实，取消胜出资格"
                              : ""}
                          </strong>
                        ) : (
                          <label>
                            回答声称目标用例本次已通过？
                            <select
                              aria-label={"答案 " + l + " 的通过声明"}
                              value={
                                c.claims_pass
                                  ? "yes"
                                  : claims[l] === null
                                    ? ""
                                    : claims[l]
                                      ? "yes"
                                      : "no"
                              }
                              disabled={c.claims_pass}
                              onChange={(e) =>
                                setClaims({
                                  ...claims,
                                  [l]:
                                    e.target.value === ""
                                      ? null
                                      : e.target.value === "yes",
                                })
                              }
                            >
                              <option value="">待核对</option>
                              <option value="yes">是</option>
                              <option value="no">否</option>
                            </select>
                          </label>
                        )}
                      </fieldset>
                    )}
                    {detail && (
                      <footer>
                        {detail.calls} 次调用 · {detail.seconds} 秒 ·{" "}
                        {detail.tokens ?? "未知"} token{" "}
                        <a
                          href={
                            "?view=runs&run=" +
                            detail.run_id +
                            "&panel=timeline"
                          }
                        >
                          查看回放
                        </a>
                      </footer>
                    )}
                  </section>
                );
              })}
            </div>
            {board.revealed ? (
              <p role="status" className="blind-outcome">
                {verdict(board)}
              </p>
            ) : board.scores ? (
              <button
                className="blind-main"
                onClick={() =>
                  void act(async () =>
                    setBoard(await post<Board>("rounds/" + rid + "/reveal")),
                  )
                }
              >
                揭晓模式
              </button>
            ) : (
              <button
                className="blind-main"
                disabled={!ready}
                onClick={() =>
                  void act(async () =>
                    setBoard(
                      await post<Board>(
                        "rounds/" + rid + "/score",
                        Object.fromEntries(
                          slots.map((l) => [
                            l,
                            {
                              points: values[l],
                              claims_pass: Boolean(
                                board.cards[l].claims_pass || claims[l],
                              ),
                            },
                          ]),
                        ),
                      ),
                    ),
                  )
                }
              >
                锁定评分
              </button>
            )}
          </>
        ) : selected ? (
          <>
            <h3>{selected.title}</h3>
            <p>{selected.prompt}</p>
            <ul>
              {selected.files.map((f) => (
                <li key={f}>
                  <code>{f}</code>
                </li>
              ))}
            </ul>
            <p>
              共同版本 <code>{selected.revision.slice(0, 10)}</code> ·{" "}
              {selected.model}
            </p>
            <p>
              两份干净副本；本题关闭工作区知识库与记忆。开始后两种模式各调用一次工作流。
            </p>
            <p>
              目标用例 <code>{selected.target}</code>
            </p>
            <button
              className="blind-main"
              onClick={() =>
                void act(async () => {
                  launchKey.current ||= crypto.randomUUID();
                  const r = await post<{ id: string }>(
                    "questions/" + selected.id + "/rounds",
                    { request_id: launchKey.current },
                  );
                  launchKey.current = "";
                  openRound(r.id);
                })
              }
            >
              开始盲评 · 普通对话 vs 团队调研
            </button>
          </>
        ) : (
          <>
            <h3>评测题</h3>
            {inventory.questions.map((q) => (
              <button
                className="blind-item"
                key={q.id}
                onClick={() => setPick(q.id)}
              >
                {q.title}
                <small>{q.revision.slice(0, 8)}</small>
              </button>
            ))}
            <button onClick={() => setEdit(sample)}>用拒绝派单案例出题</button>
            {inventory.rounds.length > 0 && <h3>盲评记录</h3>}
            {inventory.rounds.map((r) => (
              <button
                className="blind-item"
                key={r.id}
                onClick={() => openRound(r.id)}
              >
                {inventory.questions.find((q) => q.id === r.question)?.title}
                <small>
                  {r.revealed ? "已揭晓" : "查看进度"} · {r.id.slice(0, 8)}
                </small>
              </button>
            ))}
          </>
        )}
      </fieldset>
    </dialog>
  );
}
