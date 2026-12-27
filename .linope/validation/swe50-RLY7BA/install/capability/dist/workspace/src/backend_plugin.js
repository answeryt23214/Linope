import path from "node:path";
import { mkdtemp, readFile, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
export class ExecResult {
    exit_code;
    stdout;
    stderr;
    constructor(exit_code, stdout, stderr) {
        this.exit_code = exit_code;
        this.stdout = stdout;
        this.stderr = stderr;
    }
    ok() {
        return this.exit_code === 0;
    }
}
export class DockerBackend {
    commands;
    container;
    workdir;
    constructor(commands, container, workdir = "/workspace") {
        this.commands = commands;
        this.container = container;
        this.workdir = workdir;
    }
    async getcwd() {
        return this.workdir;
    }
    join_path(...parts) {
        return path.posix.join(...parts);
    }
    async exec_shell(command, options = {}) {
        const result = await this.commands
            .run([
            "docker",
            "exec",
            "-w",
            options.cwd || this.workdir,
            this.container,
            ...command,
        ], {
            cwd: process.cwd(),
            timeoutMs: (options.timeout ?? 300) * 1000,
            signal: options.signal,
        })
            .catch((error) => {
            if (/timed out|timeout/i.test(error instanceof Error ? error.message : String(error)))
                return { exitCode: -1, stdout: "", stderr: "timed out" };
            throw error;
        });
        return new ExecResult(result.exitCode, Buffer.from(result.stdout), Buffer.from(result.stderr));
    }
    async copy(source, destination) {
        const result = await this.commands.run(["docker", "cp", source, destination], { cwd: process.cwd(), timeoutMs: 300000 });
        if (result.exitCode)
            throw new Error(result.stderr || `docker cp failed (${result.exitCode})`);
    }
    async read_file(file) {
        const folder = await mkdtemp(path.join(tmpdir(), "linope-docker-get-"));
        try {
            const destination = path.join(folder, "payload");
            await this.copy(`${this.container}:${file}`, destination);
            return await readFile(destination);
        }
        finally {
            await rm(folder, { recursive: true, force: true });
        }
    }
    async write_file(file, data) {
        const folder = await mkdtemp(path.join(tmpdir(), "linope-docker-put-"));
        try {
            const source = path.join(folder, "payload");
            await writeFile(source, data);
            const created = await this.exec_shell([
                "mkdir",
                "-p",
                path.posix.dirname(file),
            ]);
            if (!created.ok())
                throw new Error(created.stderr.toString());
            await this.copy(source, `${this.container}:${file}`);
        }
        finally {
            await rm(folder, { recursive: true, force: true });
        }
    }
}
export const build_backend = (commands, container, workdir) => new DockerBackend(commands, container, workdir);
export const PLUGIN_NAME = "sandbox_workspace_backend";
export const PLUGIN_VERSION = "1.0";
