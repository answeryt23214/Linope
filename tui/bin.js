#!/usr/bin/env node
import { existsSync } from 'node:fs'
import { spawn } from 'node:child_process'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'


const hinted = process.env.LINOPE_ROOT?.trim()
const root = hinted ? resolve(hinted) : resolve(dirname(fileURLToPath(import.meta.url)), '..')
const args = process.argv.slice(2)

function npmCli(name) {
  const script = resolve(dirname(process.execPath), 'node_modules', 'npm', 'bin', `${name}-cli.js`)
  return existsSync(script) ? script : ''
}

function run(command, commandArgs, options = {}) {
  const child = spawn(command, commandArgs, {
    cwd: options.cwd || process.cwd(),
    env: options.env || process.env,
    stdio: 'inherit',
    windowsHide: false,
    shell: Boolean(options.shell)
  })
  child.on('exit', (code, signal) => {
    if (signal) {
      process.kill(process.pid, signal)
      return
    }
    process.exit(code ?? 1)
  })
  child.on('error', error => {
    process.stderr.write(`${error.message}\n`)
    process.exit(1)
  })
}

function openTerminal() {
  const entry = resolve(root, 'tui', 'main.ts')
  const tsx = resolve(root, 'node_modules', 'tsx', 'dist', 'cli.mjs')
  const env = { ...process.env, LINOPE_ROOT: process.env.LINOPE_ROOT?.trim() || root }
  if (existsSync(tsx)) {
    run(process.execPath, [tsx, entry], { env })
    return
  }
  const npx = npmCli('npx')
  if (npx) {
    run(process.execPath, [npx, '--yes', 'tsx', entry], { env })
    return
  }
  run(process.platform === 'win32' ? 'npx.cmd' : 'npx', ['--yes', 'tsx', entry], {
    env,
    shell: process.platform === 'win32'
  })
}

function openDesktop() {
  const desktop = resolve(root, 'ui')
  if (!existsSync(resolve(desktop, 'package.json'))) {
    process.stderr.write('The Linope desktop files are not available in this checkout.\n')
    process.exit(1)
  }
  const npm = npmCli('npm')
  if (npm) {
    run(process.execPath, [npm, 'run', 'desktop'], {
      cwd: desktop,
      env: { ...process.env, LINOPE_ROOT: process.env.LINOPE_ROOT?.trim() || root }
    })
    return
  }
  run(process.platform === 'win32' ? 'npm.cmd' : 'npm', ['run', 'desktop'], {
    shell: process.platform === 'win32',
    cwd: desktop,
    env: { ...process.env, LINOPE_ROOT: process.env.LINOPE_ROOT?.trim() || root }
  })
}


if (args.length === 0 || (args.length === 1 && args[0] === 'terminal')) {
  openTerminal()
} else if (args.length === 1 && args[0] === 'desktop') {
  openDesktop()
} else {
  process.stderr.write('未连接：本轮迁移保留独立界面，不执行后端命令。\n')
  process.exitCode = 2
}
