import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "..");
const tmpDir = path.join(__dirname, ".tmp");
const uploadsDir = path.join(tmpDir, "uploads");
const dbPath = path.join(tmpDir, "e2e_meridian.db");

// Reset isolated runtime state once per Playwright run
fs.rmSync(tmpDir, { recursive: true, force: true });
fs.mkdirSync(uploadsDir, { recursive: true });

const winVenvPython = path.join(repoRoot, "backend", ".venv", "Scripts", "python.exe");
const posixVenvPython = path.join(repoRoot, "backend", ".venv", "bin", "python");

const pythonBin = process.env.PYTHON_BIN
  ? process.env.PYTHON_BIN
  : fs.existsSync(winVenvPython)
    ? winVenvPython
    : fs.existsSync(posixVenvPython)
      ? posixVenvPython
      : process.platform === "win32"
        ? "python"
        : "python3";

const child = spawn(
  pythonBin,
  ["-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "127.0.0.1", "--port", "8000"],
  {
    cwd: repoRoot,
    stdio: "inherit",
    env: {
      ...process.env,
      GEMINI_API_KEY: "",
      RUNTIME_DIR: tmpDir,
      UPLOADS_DIR: uploadsDir,
      SQLITE_DB_PATH: dbPath,
      CORS_ORIGINS: "http://localhost:5173,http://127.0.0.1:5173"
    }
  }
);

const shutdown = (signal) => {
  if (!child.killed) {
    child.kill(signal);
  }
};

process.on("SIGINT", () => shutdown("SIGINT"));
process.on("SIGTERM", () => shutdown("SIGTERM"));

child.on("exit", (code, signal) => {
  if (signal) {
    process.kill(process.pid, signal);
    return;
  }
  process.exit(code ?? 0);
});
