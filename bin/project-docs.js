#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const crypto = require("node:crypto");
const { spawn, spawnSync } = require("node:child_process");
const { config: { skills_cli_version: skillsCliVersion } } = require("../package.json");

const source = path.resolve(__dirname, "..");
const dependencies = [["brainstorming", "obra/superpowers"], ["grilling", "mattpocock/skills"], ["domain-modeling", "mattpocock/skills"]];
const projectSkills = ["project-docs", "project-docs-api", "project-docs-lifecycle", "project-docs-overview", "project-docs-product", "project-docs-engineering"];
const marker = ".project-docs-managed.json";

let interrupted;
let cancelChild;
for (const [signal, code] of [["SIGINT", 130], ["SIGTERM", 143]]) {
  process.on(signal, () => {
    interrupted = signal;
    process.exitCode = code;
    cancelChild?.(signal);
  });
}

async function cancellationCheckpoint() {
  await new Promise(resolve => setImmediate(resolve));
  if (interrupted) throw new Error(`安装已中断: ${interrupted}`);
}

function fingerprint(directory) {
  const hash = crypto.createHash("sha256");
  function visit(dir, prefix = "") {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
      const relative = path.join(prefix, entry.name);
      if (relative === marker) continue;
      const item = path.join(dir, entry.name);
      if (entry.isSymbolicLink()) throw new Error(`拒绝处理包含符号链接的依赖: ${item}`);
      if (entry.name === "__pycache__" && entry.isDirectory()) {
        if (fs.readdirSync(item, { withFileTypes: true }).some(file => !file.isFile() || !file.name.endsWith(".pyc"))) throw new Error(`缓存目录包含用户文件: ${item}`);
        continue;
      }
      hash.update(JSON.stringify([relative, entry.isDirectory() ? "directory" : "file", fs.statSync(item).mode & 0o777]));
      if (entry.isDirectory()) visit(item, relative);
      else if (entry.isFile()) hash.update(fs.readFileSync(item));
      else throw new Error(`不支持的文件类型: ${item}`);
    }
  }
  visit(directory);
  return hash.digest("hex");
}

async function main(args) {
  let agent = "codex", global = false, withDeps = false;
  for (let i = 0; i < args.length; i++) {
    const arg = args[i];
    if (arg === "--help" || arg === "-h") {
      console.log("Usage: project-docs-skills [--agent codex|claude-code] [--global] [--with-deps]");
      return;
    } else if (arg === "--agent" || arg === "-a") agent = args[++i];
    else if (arg === "--global" || arg === "-g") global = true;
    else if (arg === "--with-deps") withDeps = true;
    else throw new Error(`未知参数: ${arg}`);
  }
  if (!["codex", "claude-code"].includes(agent)) throw new Error("--agent 仅支持 codex 或 claude-code");
  const home = os.homedir();
  const skillRoot = path.join(global ? home : process.cwd(), agent === "codex" ? ".agents/skills" : ".claude/skills");
  // shortcut: serialize this user's installs, use scoped locks if parallel installs become necessary.
  const lockParent = path.join(home, ".agents");
  const installLock = path.join(lockParent, ".project-docs-install.lock");
  fs.mkdirSync(lockParent, { recursive: true });
  try { fs.mkdirSync(installLock); } catch (error) {
    if (error.code === "EEXIST") throw new Error(`已有安装进行中或遗留安装锁，请检查后处理: ${installLock}`);
    throw error;
  }
  try {
  for (const name of projectSkills) {
    const directory = path.join(skillRoot, name);
    if (global && agent === "codex") {
      const hostEntry = path.join(process.env.CODEX_HOME || path.join(home, ".codex"), "skills", name);
      if (fs.lstatSync(hostEntry, { throwIfNoEntry: false }) &&
          !(fs.existsSync(directory) && fs.existsSync(hostEntry) && fs.realpathSync(directory) === fs.realpathSync(hostEntry))) {
        throw new Error(`Codex 已有同名项目 Skill，请先处理: ${hostEntry}`);
      }
    }
    const stat = fs.lstatSync(directory, { throwIfNoEntry: false });
    if (!stat) continue;
    if (!stat.isDirectory() || stat.isSymbolicLink()) throw new Error(`已有项目 Skill 不是可安全更新的目录: ${directory}`);
    const metadata = fs.lstatSync(path.join(directory, marker), { throwIfNoEntry: false });
    if (metadata) {
      if (!metadata.isFile() || metadata.isSymbolicLink()) throw new Error(`不安全的项目 Skill 元数据: ${directory}`);
      let record;
      try { record = JSON.parse(fs.readFileSync(path.join(directory, marker), "utf8")); } catch { throw new Error(`无效的项目 Skill 元数据: ${directory}`); }
      if (record.source !== "project-docs" || record.fingerprint !== fingerprint(directory)) throw new Error(`已有项目 Skill 已修改或来源不符: ${directory}`);
    } else if (fingerprint(directory) !== fingerprint(path.join(source, "skills", name))) {
      throw new Error(`已有项目 Skill 不是本安装器管理的完整副本: ${directory}`);
    }
  }
  if (withDeps) {
    const hostRoot = agent === "codex"
      ? path.join(process.env.CODEX_HOME || path.join(home, ".codex"), "skills")
      : path.join(process.env.CLAUDE_HOME || path.join(home, ".claude"), "skills");
    const rootsResult = spawnSync("python3", ["-c", "import json,sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); from install_product_dependencies import visible_roots; print(json.dumps([str(p) for p in visible_roots(Path(sys.argv[2]))]))", path.join(source, "scripts"), hostRoot], { encoding: "utf8" });
    if (rootsResult.error || rootsResult.status !== 0) throw new Error(`无法检查宿主 Skill 路径: ${rootsResult.stderr || rootsResult.error}`);
    const roots = [...new Set([skillRoot, ...JSON.parse(rootsResult.stdout)])];
    for (const [name, repo] of dependencies) {
      const directory = path.join(skillRoot, name);
      for (const root of roots) {
        const candidate = path.join(root, name);
        if (path.resolve(candidate) === path.resolve(directory) || !fs.lstatSync(candidate, { throwIfNoEntry: false })) continue;
        if (fs.existsSync(directory) && fs.existsSync(candidate) && fs.realpathSync(candidate) === fs.realpathSync(directory)) continue;
        throw new Error(`其他宿主路径已有依赖，请先确认其来源: ${candidate}`);
      }
      if (!fs.existsSync(directory) && !fs.lstatSync(directory, { throwIfNoEntry: false })) continue;
      const stat = fs.lstatSync(directory);
      if (!stat.isDirectory() || stat.isSymbolicLink()) throw new Error(`已有依赖不是本安装器管理的目录: ${directory}`);
      let record;
      const metadata = fs.lstatSync(path.join(directory, marker), { throwIfNoEntry: false });
      if (!metadata?.isFile() || metadata.isSymbolicLink()) throw new Error(`已有依赖未由本安装器管理: ${directory}`);
      try { record = JSON.parse(fs.readFileSync(path.join(directory, marker), "utf8")); } catch { throw new Error(`已有依赖未由本安装器管理: ${directory}`); }
      if (record.source !== repo || record.fingerprint !== fingerprint(directory)) throw new Error(`已有依赖已修改或来源不符: ${directory}`);
    }
  }
  function runInstaller(command, args, label, { timeout, forceKill = false, captureOutput = false }) {
    if (interrupted) throw new Error(`安装已中断: ${interrupted}`);
    return new Promise((resolve, reject) => {
      const stdio = captureOutput ? ["inherit", "pipe", "inherit"] : "inherit";
      const child = spawn(command, args, { stdio, detached: process.platform !== "win32" });
      let output = "";
      child.stdout?.setEncoding("utf8").on("data", chunk => { output += chunk; });
      let forced, timedOut = false, finished = false;
      function signalChild(signal) {
        if (!child.pid) return;
        try {
          if (process.platform === "win32") child.kill(signal);
          else process.kill(-child.pid, signal);
        } catch (error) {
          if (error.code !== "ESRCH") throw error;
        }
      }
      function stop(signal) {
        signalChild(signal);
        if (forceKill) forced ||= setTimeout(() => signalChild("SIGKILL"), 1000);
      }
      cancelChild = stop;
      const deadline = setTimeout(() => { timedOut = true; stop("SIGTERM"); }, timeout);
      function finish(error, status, signal) {
        if (finished) return;
        finished = true;
        clearTimeout(deadline);
        clearTimeout(forced);
        cancelChild = undefined;
        if (error || interrupted || timedOut || status !== 0) {
          if (forceKill) signalChild("SIGKILL");
          reject(new Error(`${label} (${error?.message || interrupted || (timedOut ? "timeout" : signal || status)})`));
        } else resolve(output);
      }
      child.once("error", error => finish(error));
      child.once("close", (status, signal) => finish(null, status, signal));
    });
  }
  async function install(repo, skillNames) {
    const options = ["--yes", "--package", `skills@${skillsCliVersion}`, "--", "skills",
      "add", repo, "--skill", ...skillNames, "-a", agent, "--copy", "-y", "--json"];
    if (global) options.push("-g");
    const output = await runInstaller("npx", options, `安装失败: ${repo}`,
                                      { timeout: 180000, forceKill: true, captureOutput: true });
    try { return new Map(JSON.parse(output).map(result => [result.name, result])); }
    catch { throw new Error(`Skill 安装结果不可读: ${repo}`); }
  }
  // Use the same active global lock as the skills CLI and the Diagram installer.
  const stateHome = process.env.XDG_STATE_HOME;
  const globalLock = stateHome ? path.join(stateHome, "skills/.skill-lock.json") : path.join(home, ".agents/.skill-lock.json");
  const lockPath = global ? globalLock : path.join(process.cwd(), "skills-lock.json");
  function readLock() {
    const stat = fs.lstatSync(lockPath, { throwIfNoEntry: false });
    if (!stat) return null;
    if (!stat.isFile() || stat.isSymbolicLink()) throw new Error(`不安全的 Skill 安装记录: ${lockPath}`);
    const lock = JSON.parse(fs.readFileSync(lockPath, "utf8"));
    if (!lock || typeof lock !== "object" || !lock.skills || typeof lock.skills !== "object" || Array.isArray(lock.skills)) throw new Error(`无效的 Skill 安装记录: ${lockPath}`);
    return lock;
  }
  function snapshotLock(backup, before) {
    if (before) fs.copyFileSync(lockPath, path.join(backup, "skill-lock.before.json"));
    else fs.writeFileSync(path.join(backup, "skill-lock.absent"), "absent\n", { mode: 0o600 });
  }
  function verifyInstalledLock(repo, names, results, before) {
    const entries = readLock()?.skills;
    const local = path.isAbsolute(repo);
    function matchesOrigin(recorded) {
      if (typeof recorded !== "string" || !recorded) return false;
      if (local) return path.resolve(path.dirname(lockPath), recorded) === repo;
      return recorded.replace(/^https:\/\/github\.com\//, "").replace(/\.git$/, "") === repo;
    }
    function matchesInstallation(name, record) {
      const result = results.get(name);
      if (result?.status !== "installed" || typeof result.hash !== "string" || !/^[a-f0-9]{64}$/.test(result.hash)) return false;
      const recordedHash = global ? record.skillFolderHash : record.computedHash;
      if (recordedHash === result.hash) return true;
      // GitHub global records use a Git tree hash, or an empty value when the tree is unavailable.
      if (global && !local && typeof recordedHash === "string" && (recordedHash === "" || /^[a-f0-9]{40}$/.test(recordedHash))) {
        return Number.isFinite(Date.parse(record.updatedAt)) && record.updatedAt !== before?.skills?.[name]?.updatedAt;
      }
      return false;
    }
    const invalid = names.filter(name => {
      const record = entries?.[name];
      return record?.sourceType !== (local ? "local" : "github") || !matchesOrigin(record.source) ||
             (record.sourceUrl !== undefined && !matchesOrigin(record.sourceUrl)) || !matchesInstallation(name, record);
    });
    if (invalid.length) throw new Error(`Skill 安装记录缺失或与本次安装不符: ${lockPath} (${invalid.join(", ")})`);
    // The pinned skills CLI writes in place and can report success after a failed write.
    try { fs.accessSync(lockPath, fs.constants.W_OK); }
    catch (error) { throw new Error(`Skill 安装记录不可写: ${lockPath} (${error.code})`); }
  }
  function writeLock(contents, mode = 0o600) {
    const temporary = `${lockPath}.project-docs-${crypto.randomUUID()}`;
    fs.mkdirSync(path.dirname(lockPath), { recursive: true });
    try {
      fs.writeFileSync(temporary, contents, { flag: "wx", mode });
      fs.renameSync(temporary, lockPath);
    } finally {
      fs.rmSync(temporary, { force: true });
    }
  }
  function restoreLock(before, names, backup) {
    const snapshot = path.join(backup, "skill-lock.before.json");
    let after;
    try { after = readLock(); } catch {
      // Quarantine beside the lock. The Skill backup may be on a different filesystem.
      let quarantined = `${lockPath}.failed-${crypto.randomUUID()}`;
      try { fs.renameSync(lockPath, quarantined); }
      catch (error) {
        if (error.code !== "ENOENT") throw error;
        quarantined = null;
      }
      if (before) writeLock(fs.readFileSync(snapshot), fs.statSync(snapshot).mode & 0o777);
      return quarantined;
    }
    if (!after) {
      if (before) writeLock(fs.readFileSync(snapshot), fs.statSync(snapshot).mode & 0o777);
      return false;
    }
    for (const name of names) {
      if (before && Object.hasOwn(before.skills, name)) after.skills[name] = before.skills[name];
      else delete after.skills[name];
    }
    writeLock(JSON.stringify(after, null, 2) + "\n", fs.statSync(lockPath).mode & 0o777);
    return false;
  }
  // Diagram handles cancellation within its filesystem transaction. Let it finish the rollback.
  await runInstaller(process.env.UNDERSTAND_PYTHON || "python3", [
    path.join(source, "scripts/install_diagram_skill.py"),
    "--host", agent,
    "--legacy-suite", source,
  ], "Diagram 依赖安装失败", { timeout: 150000 });
  await cancellationCheckpoint();
  const projectLock = readLock();
  fs.mkdirSync(skillRoot, { recursive: true });
  const projectBackup = fs.mkdtempSync(path.join(skillRoot, ".project-docs-backup-"));
  snapshotLock(projectBackup, projectLock);
  const moved = [];
  let projectInstallStarted = false;
  try {
    for (const name of projectSkills) {
      const directory = path.join(skillRoot, name);
      if (fs.lstatSync(directory, { throwIfNoEntry: false })) {
        fs.renameSync(directory, path.join(projectBackup, name));
        moved.push(name);
      }
    }
    projectInstallStarted = true;
    const results = await install(source, projectSkills);
    verifyInstalledLock(source, projectSkills, results, projectLock);
    for (const name of projectSkills) {
      const directory = path.join(skillRoot, name);
      const installed = fs.lstatSync(directory, { throwIfNoEntry: false });
      if (!installed?.isDirectory() || installed.isSymbolicLink() || !fs.existsSync(path.join(directory, "SKILL.md"))) throw new Error(`不安全或不完整的项目 Skill 安装目录: ${directory}`);
      const metadata = fs.lstatSync(path.join(directory, marker), { throwIfNoEntry: false });
      if (metadata && (!metadata.isFile() || metadata.isSymbolicLink())) throw new Error(`不安全的项目 Skill 元数据: ${directory}`);
      const installedFingerprint = fingerprint(directory);
      if (installedFingerprint !== fingerprint(path.join(source, "skills", name))) throw new Error(`项目 Skill 安装不完整或内容不一致: ${directory}`);
      fs.writeFileSync(path.join(directory, marker), JSON.stringify({ source: "project-docs", fingerprint: installedFingerprint }) + "\n");
    }
    await cancellationCheckpoint();
  } catch (error) {
    try {
      if (projectInstallStarted) for (const name of projectSkills) fs.rmSync(path.join(skillRoot, name), { recursive: true, force: true });
      for (const name of moved) fs.renameSync(path.join(projectBackup, name), path.join(skillRoot, name));
      const quarantined = projectInstallStarted && restoreLock(projectLock, projectSkills, projectBackup);
      if (quarantined) error = new Error(`${error.message}; 异常安装记录: ${quarantined}; 原记录备份: ${projectBackup}`);
      else fs.rmSync(projectBackup, { recursive: true, force: true });
    } catch (restoreError) {
      throw new Error(`${error.message}; 恢复失败: ${restoreError.message}; 原项目 Skill 备份: ${projectBackup}`);
    }
    throw error;
  }
  fs.rmSync(projectBackup, { recursive: true, force: true });
  if (withDeps) for (const [name, repo] of dependencies) {
    const directory = path.join(skillRoot, name);
    const dependencyLock = readLock();
    fs.mkdirSync(skillRoot, { recursive: true });
    const backup = fs.mkdtempSync(path.join(skillRoot, ".project-docs-backup-"));
    snapshotLock(backup, dependencyLock);
    const previous = path.join(backup, "previous");
    const hadPrevious = !!fs.lstatSync(directory, { throwIfNoEntry: false });
    if (hadPrevious) fs.renameSync(directory, previous);
    try {
      const results = await install(repo, [name]);
      verifyInstalledLock(repo, [name], results, dependencyLock);
      const installed = fs.lstatSync(directory, { throwIfNoEntry: false });
      if (!installed?.isDirectory() || installed.isSymbolicLink()) throw new Error(`不安全的依赖安装目录: ${directory}`);
      if (!fs.existsSync(path.join(directory, "SKILL.md"))) throw new Error(`安装后缺少 ${directory}/SKILL.md`);
      const validation = spawnSync("python3", ["-c", "import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); from product_dependencies import REQUIRED,inspect_skill; r=inspect_skill(Path(sys.argv[2]),sys.argv[3],REQUIRED[sys.argv[3]]); print('; '.join(r['problems'])); sys.exit(bool(r['problems']))", path.join(source, "scripts"), directory, name], { encoding: "utf8" });
      if (validation.error || validation.status !== 0) throw new Error(`依赖校验失败 ${name}: ${validation.stdout || validation.stderr || validation.error}`);
      const metadata = fs.lstatSync(path.join(directory, marker), { throwIfNoEntry: false });
      if (metadata && (!metadata.isFile() || metadata.isSymbolicLink())) throw new Error(`不安全的依赖元数据: ${directory}`);
      fs.writeFileSync(path.join(directory, marker), JSON.stringify({ source: repo, fingerprint: fingerprint(directory) }) + "\n");
      await cancellationCheckpoint();
    } catch (error) {
      try {
        fs.rmSync(directory, { recursive: true, force: true });
        if (hadPrevious) fs.renameSync(previous, directory);
        const quarantined = restoreLock(dependencyLock, [name], backup);
        if (quarantined) error = new Error(`${error.message}; 异常安装记录: ${quarantined}; 原记录备份: ${backup}`);
        else fs.rmSync(backup, { recursive: true, force: true });
      } catch (restoreError) {
        throw new Error(`${error.message}; 恢复失败: ${restoreError.message}; 原依赖及安装记录备份: ${backup}`);
      }
      throw error;
    }
    fs.rmSync(backup, { recursive: true, force: true });
  }
  } finally {
    fs.rmdirSync(installLock);
  }
}

main(process.argv.slice(2)).catch(error => { console.error(error.message); process.exitCode ||= 1; });
