/** Existing Puppeteer runtime, actual delivery tests, and current-input evidence. */
import { createRequire } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { basename, dirname, join, resolve, relative, isAbsolute, sep } from 'node:path';
import { mkdir, mkdtemp, readdir, readFile, writeFile, appendFile, realpath, rename, rm, stat, lstat } from 'node:fs/promises';
import { accessSync, constants, readFileSync, realpathSync, statSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';

const require = createRequire(import.meta.url);
const runtimeRoot = dirname(dirname(fileURLToPath(import.meta.url)));
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const MIB = 1024 * 1024;
const MAX_INPUT_FILES = 4096;
const MAX_INPUT_FILE_BYTES = 8 * MIB;
const MAX_INPUT_TOTAL_MIB = 256;
async function browserRuntime() {
  // Reuse renderer precedence and parse simple CLI wrappers as data, never as shell code.
  const probe = spawnSync('python3', ['-c', `
import json, os, shlex, shutil, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from engine_paths import find_engine
cli = find_engine('mermaid')
if os.environ.get('MERMAID_OFFICIAL_CLI') and not cli:
    raise ValueError('MERMAID_OFFICIAL_CLI is unavailable; correct its executable path')
paths, config = [], None
if cli:
    path = Path(cli).resolve()
    paths.append(str(path.parent))
    if path.suffix not in ('.js', '.mjs', '.cjs'):
        lines = path.read_text().splitlines()
        if len(lines) == 2 and lines[0] == '#!/bin/sh':
            words = shlex.split(lines[1])
            if len(words) >= 4 and words[0] == 'exec' and words[-1] == '$@':
                paths.extend(str(Path(word).resolve().parent) for index, word in enumerate(words[1:-1]) if Path(word).is_absolute() and (index == 0 or Path(word).suffix in ('.js', '.mjs', '.cjs')))
                for flag in ('-p', '--puppeteerConfigFile'):
                    if flag in words:
                        config = str((path.parent / words[words.index(flag)+1]).resolve())
names = ['chrome-headless-shell']
if sys.platform != 'darwin':
    names.extend(['google-chrome', 'chromium', 'chromium-browser'])
browsers = [shutil.which(name) for name in names]
print(json.dumps({'paths': paths, 'config': config, 'browsers': [p for p in browsers if p]}))
`, join(runtimeRoot, 'scripts')], { encoding: 'utf8', timeout: 10000 });
  if (probe.error || probe.status !== 0) throw new Error(`Browser discovery failed: ${probe.error?.message || probe.stderr.trim()}. Check python3 and MERMAID_OFFICIAL_CLI.`);
  const found = JSON.parse(probe.stdout), errors = [];
  let puppeteer, executablePath = process.env.PUPPETEER_EXECUTABLE_PATH;
  const modulePath = process.env.PRODUCT_BROWSER_MODULES;
  try {
    const module = modulePath
      ? require.resolve(join(realpathSync(modulePath), 'puppeteer'))
      : require.resolve('puppeteer', { paths: [...found.paths, runtimeRoot] });
    puppeteer = require(module);
  } catch {
    errors.push('Puppeteer unavailable: correct PRODUCT_BROWSER_MODULES or the existing Mermaid installation (bash install.sh --doctor --engine mermaid).');
  }
  if (!executablePath && found.config) {
    try {
      const config = JSON.parse(readFileSync(found.config, 'utf8'));
      if (config.executablePath !== undefined && (typeof config.executablePath !== 'string' || !config.executablePath.trim())) throw new Error('executablePath must be a non-empty string');
      executablePath = config.executablePath && resolve(dirname(found.config), config.executablePath);
    } catch (error) { errors.push(`Invalid Mermaid browser config ${found.config}: ${error.message}; correct the JSON or set PUPPETEER_EXECUTABLE_PATH.`); }
  }
  const isDesktopApp = path => path && /\.app(?:[/\\]|$)/i.test(path);
  const executable = path => {
    try {
      const actual = realpathSync(path);
      accessSync(actual, constants.X_OK);
      return statSync(actual).isFile() ? actual : undefined;
    } catch { return undefined; }
  };
  if (executablePath) {
    const configured = executablePath;
    executablePath = executable(configured);
    if (isDesktopApp(configured) || isDesktopApp(executablePath)) {
      errors.push(`Desktop .app browser is blocked: ${executablePath || configured}. Set PUPPETEER_EXECUTABLE_PATH to a standalone headless browser or run in isolated CI.`);
    } else if (!executablePath) {
      errors.push(`PUPPETEER_EXECUTABLE_PATH / Mermaid executablePath is unavailable: ${configured}; correct the browser path.`);
    }
  } else {
    let cached;
    try { cached = await puppeteer?.executablePath(process.platform === 'darwin' ? { headless: 'shell' } : undefined); } catch { /* Try PATH next. */ }
    for (const candidate of [cached, ...found.browsers]) {
      if (!candidate || isDesktopApp(candidate)) continue;
      const actual = executable(candidate);
      if (actual && !isDesktopApp(actual)) {
        executablePath = actual;
        break;
      }
    }
    if (!executablePath) errors.push('Chrome/Chromium unavailable. Desktop .app browsers are blocked. Set PUPPETEER_EXECUTABLE_PATH to a standalone headless browser or run in isolated CI.');
  }
  if (errors.length) throw new Error(errors.join('\n'));
  const headless = /^chrome-headless-shell(?:\.exe)?$/i.test(basename(executablePath)) ? 'shell' : true;
  return { puppeteer, executablePath, headless };
}
export async function launchBrowser() {
  const { puppeteer, executablePath, headless } = await browserRuntime();
  return puppeteer.launch({ headless, executablePath, args: process.env.CI === 'true' ? ['--no-sandbox'] : [] });
}
async function contained(root, path) {
  if (typeof path !== 'string' || !path || isAbsolute(path)) throw new Error('Expected a delivery-relative path');
  const actual = await realpath(join(root, path));
  const local = relative(await realpath(root), actual);
  if (local === '..' || local.startsWith('../') || isAbsolute(local)) throw new Error('Path escapes delivery');
  return actual;
}
async function event(value) {
  if (process.env.PRODUCT_BROWSER_EVENTS) await appendFile(process.env.PRODUCT_BROWSER_EVENTS, JSON.stringify(value) + '\n');
}
function browserInputRoot() {
  return process.env.PRODUCT_BROWSER_SNAPSHOT_DIR || process.env.PRODUCT_DELIVERY_DIR;
}
function localPath(root, path) {
  const local = relative(root, path);
  return local === '..' || local.startsWith('..' + sep) || isAbsolute(local) ? null : local;
}

// The test entry runs inside the snapshot. Keep file imports there and allow the installed runner.
export function resolveFrozenImport(specifier, context, nextResolve) {
  if (!context.parentURL?.startsWith('file:')) return nextResolve(specifier, context);
  const snapshot = process.env.PRODUCT_BROWSER_SNAPSHOT_DIR;
  const parent = snapshot && localPath(snapshot, fileURLToPath(context.parentURL));
  if (!parent) return nextResolve(specifier, context);
  if (specifier.startsWith('.') || specifier.startsWith('file:') || isAbsolute(specifier)) {
    const root = process.env.PRODUCT_DELIVERY_DIR;
    const input = isAbsolute(specifier) ? pathToFileURL(specifier)
      : new URL(specifier, pathToFileURL(join(root, parent)));
    const path = fileURLToPath(input);
    if (localPath(snapshot, path) === null) {
      const local = localPath(root, path);
      if (local !== null) {
        const frozen = pathToFileURL(join(snapshot, local));
        frozen.search = input.search;
        frozen.hash = input.hash;
        specifier = frozen.href;
      } else {
        let canonical;
        try { canonical = realpathSync(path); } catch { /* The resolver reports a missing import. */ }
        if (canonical === fileURLToPath(import.meta.url)) specifier = import.meta.url;
      }
    }
  }
  const checked = result => {
    if (result.url.startsWith('file:') && result.url !== import.meta.url &&
        localPath(snapshot, fileURLToPath(result.url)) === null) {
      throw new Error(`Journey file import is outside the delivery snapshot: ${specifier}`);
    }
    return result;
  };
  const resolved = nextResolve(specifier, context);
  return typeof resolved.then === 'function' ? resolved.then(checked) : checked(resolved);
}
export { resolveFrozenImport as resolve };

async function pageIdentity(page) {
  const root = await realpath(browserInputRoot());
  const url = new URL(page.url());
  if (url.protocol !== 'file:') throw new Error('Evidence requires a delivery-local HTML page');
  const path = await contained(root, relative(root, fileURLToPath(url)));
  return { path: relative(root, path), sha256: hash(await readFile(path)) };
}
export async function openPage(browser, path = 'prototype.html', viewport = { width: 1440, height: 1000 }) {
  const input = browserInputRoot();
  if (!input) throw new Error('PRODUCT_DELIVERY_DIR is required');
  const root = await realpath(input);
  const page = await browser.newPage();
  if (process.env.PRODUCT_BROWSER_INPUTS_FILE) {
    const source = JSON.parse(await readFile(process.env.PRODUCT_BROWSER_INPUTS_FILE, 'utf8'));
    await page.setRequestInterception(true);
    page.on('request', async request => {
      try {
        const url = new URL(request.url());
        if (url.protocol === 'data:') return await request.continue();
        if (url.protocol !== 'file:') throw new Error('Browser resources must be snapshotted delivery inputs');
        const path = await contained(root, relative(root, fileURLToPath(url)));
        if (!Object.hasOwn(source, relative(root, path))) throw new Error('Browser resource is excluded from the input snapshot');
        await request.continue();
      } catch (error) {
        process.exitCode = 1;
        await event({ error: error.message });
        await request.abort();
      }
    });
  }
  page.on('pageerror', error => { process.exitCode = 1; void event({ error: error.message }); });
  page.on('requestfailed', request => { process.exitCode = 1; void event({ error: request.failure()?.errorText || 'resource failed' }); });
  await page.setViewport(viewport);
  await page.goto(pathToFileURL(await contained(root, path)).href, { waitUntil: 'load' });
  await event({ page: await pageIdentity(page) });
  return page;
}
export async function stable(page) {
  await page.evaluate(async () => {
    await document.fonts.ready;
    await Promise.all([...document.images].map(image => image.decode().catch(() => {})));
    await Promise.all(document.getAnimations().filter(animation => Number.isFinite(animation.effect?.getComputedTiming().endTime))
      .map(animation => animation.finished.catch(() => {})));
    await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
  });
}
async function ordinaryOutput(path) {
  try {
    if (!(await lstat(path)).isFile()) throw new Error('Output must be an ordinary file, not a symlink');
  } catch (error) { if (error.code !== 'ENOENT') throw error; }
}
export async function capture(page, filename, { role, scenario }) {
  if (!role || !scenario || !/^[a-zA-Z0-9._-]+\.png$/.test(filename)) throw new Error('Capture requires a PNG filename, role and scenario');
  await stable(page);
  const directory = process.env.PRODUCT_SCREENSHOT_DIR;
  if (!directory) throw new Error('PRODUCT_SCREENSHOT_DIR is required');
  await mkdir(directory, { recursive: true });
  if (await realpath(directory) !== resolve(directory)) throw new Error('Capture directory cannot be a symlink');
  const path = join(directory, filename);
  const identity = await pageIdentity(page);
  const pixels = await page.screenshot({ fullPage: true });
  if (JSON.stringify(identity) !== JSON.stringify(await pageIdentity(page))) throw new Error('Page changed during screenshot capture');
  try {
    await writeFile(path, pixels, { flag: 'wx' });
  } catch (error) {
    if (error.code === 'EEXIST') throw new Error(`Capture filename already used: ${filename}`);
    throw error;
  }
  await event({ page: identity, screenshot: { path: relative(process.env.PRODUCT_DELIVERY_DIR, path), sha256: hash(pixels), viewport: page.viewport(), role, scenario, page: identity } });
}
async function inputs(root, snapshotRoot) {
  const paths = [];
  let remaining = MAX_INPUT_TOTAL_MIB * MIB;
  function consume(size) {
    if (size > MAX_INPUT_FILE_BYTES) throw new Error('Delivery snapshot limit exceeded');
    if (size > remaining) throw new Error(`Delivery snapshot total limit exceeded (${MAX_INPUT_TOTAL_MIB} MiB)`);
    remaining -= size;
  }
  async function walk(directory) {
    const entries = await readdir(directory, { withFileTypes: true });
    for (const item of entries.sort((a, b) => a.name.localeCompare(b.name))) {
      const path = join(directory, item.name), local = relative(root, path);
      if (directory === root && ['evidence', 'bundle.json', 'review.md'].includes(item.name)) continue;
      if (item.isSymbolicLink()) throw new Error('Snapshot requires ordinary files, not symlinks');
      if (item.isDirectory()) await walk(path);
      else if (item.isFile()) {
        if (paths.length >= MAX_INPUT_FILES) throw new Error('Delivery snapshot limit exceeded');
        consume((await stat(path)).size);
        paths.push([path, local]);
      }
    }
  }
  await walk(root);
  const files = Object.create(null);
  remaining = MAX_INPUT_TOTAL_MIB * MIB;
  for (const [path, local] of paths) {
    const bytes = await readFile(path);
    consume(bytes.length);
    if (snapshotRoot) {
      const copy = join(snapshotRoot, local);
      await mkdir(dirname(copy), { recursive: true });
      await writeFile(copy, bytes, { flag: 'wx', mode: 0o400 });
    }
    files[local] = hash(bytes);
  }
  return files;
}
async function run(directory, test) {
  const root = await realpath(directory);
  const path = await contained(root, test);
  test = relative(root, path);
  const evidence = join(root, 'evidence');
  // Evidence is local output only: reject a pre-existing link before creating files.
  await mkdir(evidence, { recursive: true });
  if (await realpath(evidence) !== evidence) throw new Error('Evidence directory cannot be a symlink');
  const latest = join(evidence, 'browser.json');
  await ordinaryOutput(latest);
  const runEvidence = await mkdtemp(join(evidence, 'run-'));
  const events = join(runEvidence, 'browser-events.jsonl');
  const report = { schemaVersion: 1, tool: 'product-browser-v1', result: 'unverified', exitCode: null,
    tests: 0, passed: 0, failed: 0, skipped: 0, errors: [], source: {}, test, screenshots: [], pages: [],
    evidenceDirectory: relative(root, runEvidence),
    runnerFingerprint: hash(await readFile(fileURLToPath(import.meta.url))) };
  let snapshotDirectory;
  try {
    const probe = await launchBrowser();
    report.environment = { node: process.version, platform: process.platform, browser: await probe.version() };
    await probe.close();
    snapshotDirectory = await mkdtemp(join(tmpdir(), 'product-browser-inputs-'));
    const snapshotRoot = join(await realpath(snapshotDirectory), 'delivery');
    // Serve browser resources from the same bytes used to build the receipt's inventory.
    report.source = await inputs(root, snapshotRoot);
    if (!Object.hasOwn(report.source, test)) throw new Error('Test entry must be a snapshotted delivery input');
    const snapshot = join(snapshotDirectory, 'inputs.json');
    await writeFile(snapshot, JSON.stringify(report.source), { mode: 0o600 });
    await writeFile(events, '');
    const snapshotTest = join(snapshotRoot, test);
    const runner = JSON.stringify(import.meta.url);
    const loader = `import * as hooks from 'node:module';
      import {resolveFrozenImport} from ${runner};
      if (hooks.registerHooks) hooks.registerHooks({resolve: resolveFrozenImport});
      else hooks.register(${runner});`;
    const argv = ['--import', 'data:text/javascript,' + encodeURIComponent(loader),
      '--test', '--test-reporter=tap', snapshotTest];
    const result = spawnSync(process.execPath, argv, { cwd: snapshotRoot, encoding: 'utf8', timeout: 120000, maxBuffer: 4 * 1024 * 1024,
      env: { ...process.env, PRODUCT_DELIVERY_DIR: root, PRODUCT_SCREENSHOT_DIR: runEvidence, PRODUCT_BROWSER_EVENTS: events,
        PRODUCT_BROWSER_INPUTS_FILE: snapshot, PRODUCT_BROWSER_SNAPSHOT_DIR: snapshotRoot } });
    await writeFile(join(runEvidence, 'browser.tap'), (result.stdout || '') + (result.stderr || ''));
    report.argv = [process.execPath, ...argv];
    report.exitCode = result.status;
    for (const [key, label] of [['tests', 'tests'], ['passed', 'pass'], ['failed', 'fail'], ['skipped', 'skipped']]) {
      report[key] = Number((result.stdout || '').match(new RegExp(`^# ${label} (\\d+)$`, 'm'))?.[1] || 0);
    }
    const observations = (await readFile(events, 'utf8')).split('\n').filter(Boolean).map(line => JSON.parse(line));
    report.errors = observations.filter(item => item.error).map(item => item.error);
    report.screenshots = observations.filter(item => item.screenshot).map(item => item.screenshot);
    report.pages = [...new Map(observations.filter(item => item.page).map(item => [JSON.stringify(item.page), item.page])).values()];
    if (result.error) report.errors.push(result.error.message);
    if (report.pages.length === 0) report.errors.push('No prototype page was observed during tests');
    // Node counts an empty test file as one passing file; require an explicit case.
    const cases = [...(result.stdout || '').matchAll(/^\s*# Subtest: (.+)$/gm)].map(match => match[1]);
    if (!cases.some(name => name !== snapshotTest && name !== test)) report.errors.push('No explicit test cases executed');
    if (JSON.stringify(report.source) !== JSON.stringify(await inputs(root))) report.errors.push('Delivery inputs changed while testing');
    report.result = report.exitCode === 0 && report.tests > 0 && report.passed === report.tests && report.failed === 0 && report.skipped === 0 && report.errors.length === 0 ? 'pass' : 'fail';
  } catch (error) { report.errors.push(error.message); }
  finally {
    if (snapshotDirectory) await rm(snapshotDirectory, { recursive: true, force: true });
  }
  const serialized = JSON.stringify(report, null, 2) + '\n';
  await writeFile(join(runEvidence, 'browser.json'), serialized);
  const pending = join(runEvidence, 'latest.json');
  await writeFile(pending, serialized);
  await rename(pending, latest);
  return report;
}
if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    const args = process.argv.slice(2);
    if (args.length === 1 && args[0] === '--doctor') {
      const { executablePath, headless } = await browserRuntime();
      process.stdout.write(JSON.stringify({ result: 'ready', executablePath, headless }) + '\n');
    } else {
      if (args.length !== 4 || args[0] !== '--directory' || args[2] !== '--test') throw new Error('Usage: node product_browser.mjs --doctor | --directory <delivery> --test <journey.test.mjs>');
      const report = await run(args[1], args[3]);
      process.stdout.write(JSON.stringify(report) + '\n');
      process.exitCode = report.result === 'pass' ? 0 : report.result === 'unverified' ? 2 : 1;
    }
  } catch (error) { process.stderr.write(error.message + '\n'); process.exitCode = 2; }
}
