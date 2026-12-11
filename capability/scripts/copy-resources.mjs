import { readdir, mkdir, copyFile } from 'node:fs/promises'
import { resolve, join } from 'node:path'
import { fileURLToPath } from 'node:url'
const root = fileURLToPath(new URL('../', import.meta.url))
async function copy(dir, output) {
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    if (['node_modules', 'dist', 'build', '__pycache__'].includes(entry.name)) continue
    const source = join(dir, entry.name), target = join(output, entry.name)
    if (entry.isDirectory()) await copy(source, target)
    else if ((/\.(json|md)$/.test(entry.name) || ['loop.mjs','loop.test.mjs','loop.d.mts','LICENSE.deepseek'].includes(entry.name)) && !['package.json', 'package-lock.json', 'tsconfig.json'].includes(entry.name)) {
      await mkdir(output, { recursive: true }); await copyFile(source, target)
    }
  }
}
await copy(root, resolve(root, 'dist'))
