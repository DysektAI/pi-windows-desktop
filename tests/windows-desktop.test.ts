import assert from "node:assert/strict";
import test from "node:test";
import type { ExtensionAPI, ExtensionToolContext, ToolDefinition } from "@earendil-works/pi-coding-agent";
import windowsDesktop from "../extensions/windows-desktop/index.ts";

const expectedTools = [
  "desktop_screenshot", "mouse_click", "mouse_move", "mouse_drag", "mouse_scroll",
  "type_text", "press_hotkey", "list_windows", "focus_window", "get_cursor",
];

function register() {
  const tools: ToolDefinition[] = [];
  const hooks: string[] = [];
  windowsDesktop({
    registerTool(tool: ToolDefinition) { tools.push(tool); },
    on(event: string) { hooks.push(event); },
  } as unknown as ExtensionAPI);
  return { tools, hooks };
}

test("non-Windows hosts register neither desktop tools nor prompt hooks", () => {
  const original = Object.getOwnPropertyDescriptor(process, "platform");
  assert.ok(original);
  Object.defineProperty(process, "platform", { ...original, value: "linux" });
  try {
    assert.deepEqual(register(), { tools: [], hooks: [] });
  } finally {
    Object.defineProperty(process, "platform", original);
  }
});

test("native Windows registers each desktop tool once and can invoke the packaged driver", {
  skip: process.platform !== "win32",
}, async () => {
  const { tools, hooks } = register();
  assert.deepEqual(tools.map(({ name }) => name), expectedTools);
  assert.deepEqual(hooks, ["before_agent_start"]);
  const readCursor = tools.find((tool) => tool.name === "get_cursor");
  assert.ok(readCursor?.execute);
  const result = await readCursor.execute("cursor-smoke", {}, undefined, undefined, {} as ExtensionToolContext);
  const details = result.details as { status: string; cursor: { x: number; y: number } };
  assert.equal(details.status, "ok");
  assert.ok(Number.isInteger(details.cursor.x) && Number.isInteger(details.cursor.y));
});
