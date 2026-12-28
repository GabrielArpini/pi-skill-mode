import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { getCurrentSystemMessage } from "@earendil-works/pi-ai";
import { getAgentDir, type ExtensionAPI, type ExtensionContext } from "@earendil-works/pi-coding-agent";

type Selection = { name: string; filePath: string; baseDir: string };
type ActiveMode = { selection: Selection; instructions: string };
type ModeEntry = { mode: ActiveMode | null };
type Config = { defaultSkill?: string };

const entryType = "skill-mode.selection";
const section = "active_skill_mode";
const configPath = () => join(getAgentDir(), "skill-mode.json");

function readConfig(): Config {
	let text: string;
	try {
		text = readFileSync(configPath(), "utf8");
	} catch (error) {
		if ((error as NodeJS.ErrnoException).code === "ENOENT") return {};
		throw error;
	}
	const config = JSON.parse(text);
	const isObject = typeof config === "object" && config !== null && !Array.isArray(config);
	if (!isObject || !["string", "undefined"].includes(typeof config.defaultSkill)) {
		throw new Error('expected {"defaultSkill": "<skill name>"}');
	}
	return config;
}

function writeDefault(name: string | undefined) {
	const config = { ...readConfig(), defaultSkill: name };
	mkdirSync(getAgentDir(), { recursive: true });
	writeFileSync(configPath(), `${JSON.stringify(config, null, 2)}\n`);
}

function load(selection: Selection): ActiveMode {
	const content = readFileSync(selection.filePath, "utf8");
	const body = content.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, "").trim();
	const instructions = `<skill name="${selection.name}" location="${selection.filePath}">\nReferences are relative to ${selection.baseDir}.\n\n${body}\n</skill>`;
	return { selection, instructions };
}

export default function skillMode(pi: ExtensionAPI) {
	let mode: ActiveMode | "none" | "undecided" = "undecided";
	let pending: { name: string; fromFlag: boolean } | undefined;
	let failed = false;

	pi.registerFlag("skill-mode", {
		description: "Start the session with this skill as its mode",
		type: "string",
	});

	function badge(ctx: ExtensionContext) {
		const label = pending
			? `Mode: ${pending.name} (pending)`
			: typeof mode === "object"
				? `Mode: ${mode.selection.name}`
				: failed
					? "Mode: unavailable"
					: undefined;
		ctx.ui.setStatus("skill-mode", label);
	}

	function save(next: ActiveMode | "none") {
		pi.appendEntry(entryType, { mode: next === "none" ? null : next } satisfies ModeEntry);
		mode = next;
		pending = undefined;
		failed = false;
	}

	function report(ctx: ExtensionContext, message: string) {
		if (ctx.hasUI) ctx.ui.notify(message, "error");
		else console.error(message);
	}

	function fail(ctx: ExtensionContext, source: string, error: unknown) {
		mode = "none";
		failed = true;
		const reason = error instanceof Error ? error.message : String(error);
		report(ctx, `Skill mode: cannot use ${source}: ${reason}. No skill mode is active.`);
	}

	function restore(ctx: ExtensionContext, applyFlag: boolean) {
		mode = "undecided";
		pending = undefined;
		failed = false;
		for (const entry of ctx.sessionManager.getBranch()) {
			if (entry.type === "custom" && entry.customType === entryType) {
				mode = (entry.data as ModeEntry | undefined)?.mode ?? "none";
			}
		}
		const value = applyFlag ? pi.getFlag("skill-mode") : undefined;
		const flag = typeof value === "string" ? value.trim() : "";
		if (flag) {
			pending = { name: flag, fromFlag: true };
		} else if (mode === "undecided") {
			try {
				const name = readConfig().defaultSkill;
				if (name) pending = { name, fromFlag: false };
			} catch (error) {
				fail(ctx, configPath(), error);
			}
		}
		badge(ctx);
	}

	function activatePending(ctx: ExtensionContext, skills: Selection[]) {
		const request = pending;
		pending = undefined;
		if (!request) {
			if (mode === "undecided") mode = "none";
			return;
		}
		try {
			const skill = skills.find((item) => item.name === request.name);
			if (!skill) throw new Error("no skill with that name was found");
			save(load({ name: skill.name, filePath: skill.filePath, baseDir: skill.baseDir }));
		} catch (error) {
			const source = request.fromFlag ? `--skill-mode ${request.name}` : `default skill "${request.name}"`;
			fail(ctx, source, error);
			if (request.fromFlag && !ctx.hasUI) process.exitCode = 1;
		}
	}

	pi.on("session_start", (event, ctx) => restore(ctx, event.reason === "startup" || event.reason === "new"));
	pi.on("session_tree", (_event, ctx) => restore(ctx, false));

	pi.on("before_agent_start", (event, ctx) => {
		activatePending(ctx, event.systemPromptOptions.skills ?? []);
		badge(ctx);
		if (typeof mode !== "object") return;
		// Another extension already replaced the whole prompt, so sections are ignored.
		if (event.systemPromptOptions.forceSystemPrompt !== undefined) {
			return { systemPrompt: `${event.systemPrompt}\n\n<${section}>\n${mode.instructions}\n</${section}>` };
		}
		event.systemPromptOptions.sections[section] = mode.instructions;
	});

	// On some models Pi sends a changed section as a later system message and keeps the old text.
	pi.on("context_with_system", (event) => {
		const used = event.messages.some((m) => m.role === "system" && m.sections && section in m.sections);
		if (!used) return;
		const current = getCurrentSystemMessage(event.messages)?.sections?.[section];
		return {
			messages: event.messages.flatMap((message, index): typeof event.messages => {
				if (message.role !== "system") return [message];
				const sections = { ...message.sections };
				delete sections[section];
				if (index === 0 && current) sections[section] = current;
				const empty =
					!message.content?.length &&
					!Object.keys(sections).length &&
					!message.toolsAdded &&
					!message.toolsRemoved;
				return index > 0 && empty ? [] : [{ ...message, sections }];
			}),
		};
	});

	async function pick(ctx: ExtensionContext, title: string, options: string[]) {
		if (!ctx.hasUI) {
			report(ctx, "Use /skill-mode <name>, /skill-mode off or /skill-mode default <name|off>");
			return;
		}
		const sessionId = ctx.sessionManager.getSessionId();
		const leafId = ctx.sessionManager.getLeafId();
		const choice = await ctx.ui.select(title, options);
		if (!ctx.isIdle()) {
			ctx.ui.notify("Wait for the current run to finish before changing skill mode", "warning");
			return;
		}
		if (ctx.sessionManager.getSessionId() !== sessionId || ctx.sessionManager.getLeafId() !== leafId) return;
		return choice;
	}

	pi.registerCommand("skill-mode", {
		description: "Keep a skill active: <name> | off | default <name|off> to set it for new sessions",
		handler: async (args, ctx) => {
			if (!ctx.isIdle()) {
				ctx.ui.notify("Wait for the current run to finish before changing skill mode", "warning");
				return;
			}
			const skills = ctx.getSystemPromptOptions().skills ?? [];
			const options = [...skills.map((skill) => skill.name), "off"];
			const words = args.trim().split(/\s+/).filter(Boolean);
			const setDefault = words[0] === "default";
			if (setDefault) words.shift();

			try {
				let choice: string | undefined = words.join(" ");
				if (!choice) {
					const title = setDefault
						? `Default skill for new sessions (now: ${readConfig().defaultSkill ?? "off"})`
						: "Skill mode for this session";
					choice = await pick(ctx, title, options);
				}
				if (!choice) return;

				if (choice === "off") {
					if (setDefault) {
						writeDefault(undefined);
						ctx.ui.notify("New sessions will start without a skill mode", "info");
					} else save("none");
				} else {
					const skill = skills.find((item) => item.name === choice);
					if (!skill) {
						ctx.ui.notify(`Unknown skill: ${choice}`, "error");
						return;
					}
					const chosen = load({ name: skill.name, filePath: skill.filePath, baseDir: skill.baseDir });
					if (setDefault) {
						writeDefault(skill.name);
						ctx.ui.notify(`${skill.name} is active and will load in new sessions`, "info");
					}
					save(chosen);
				}
			} catch (error) {
				report(ctx, `Skill mode (${configPath()}): ${error instanceof Error ? error.message : String(error)}`);
				return;
			}
			badge(ctx);
		},
	});
}
