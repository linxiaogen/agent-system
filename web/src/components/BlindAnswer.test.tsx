import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { BlindAnswer } from "./BlindAnswer";

it("只展开本答案凭据内的单行、区间和非连续行", () => {
  const reads = [
    {
      id: "demo",
      kind: "test_file",
      path: "test.py",
      start: 79,
      end: 81,
      excerpt: "else:\nassert unchanged\nassert no_worker",
    },
  ];
  const html = renderToStaticMarkup(
    <BlindAnswer
      text="拒绝后【读取:demo:80,81-81】。另一次的凭据【读取:other:80】。越界【读取:demo:76】。"
      reads={reads}
    />,
  );
  expect(html).toContain("test.py · L80");
  expect(html).toContain("<pre>assert unchanged</pre>");
  expect(html).toContain("<pre>assert no_worker</pre>");
  expect(html).toContain("未匹配的读取引用 · other:80");
  expect(html).toContain("未匹配的读取引用 · demo:76");
});
