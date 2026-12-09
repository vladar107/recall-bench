import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const B = dirname(fileURLToPath(import.meta.url));
const GUARD = join(B, "skill_guard.py");
const SKILL_FILE = join(B, "runhome/.claude/skills/claudescope-history/SKILL.md");

const BLOCK_PREFIX = "blocked by skill_guard";

export default function (pi: ExtensionAPI) {
	pi.on("tool_call", async (event, ctx) => {
		if (event.toolName !== "bash") {
			return { block: true, reason: `${BLOCK_PREFIX}: tool ${event.toolName} is not allowed in this arm` };
		}
		const command = String((event.input as { command?: unknown }).command ?? "");
		try {
			const r = await pi.exec("python3", [GUARD, "--cwd", ctx.cwd, "--skill-file", SKILL_FILE, command], {
				signal: ctx.signal,
				timeout: 10000,
			});
			if (r.code !== 0 || r.killed) {
				const why = (r.stderr || r.stdout).trim().replace(/^blocked:\s*/, "");
				return { block: true, reason: `${BLOCK_PREFIX}: ${why || `guard exit ${r.code}`}` };
			}
		} catch (e) {
			return { block: true, reason: `${BLOCK_PREFIX}: guard failed: ${e instanceof Error ? e.message : String(e)}` };
		}
		return undefined;
	});
}
