import { execFile, type ChildProcess } from "node:child_process";
import { promisify } from "node:util";

export const exec = promisify(execFile);

export async function stopTree(pid: number): Promise<boolean> {
  if (process.platform === "win32") {
    try {
      await exec("taskkill.exe", ["/PID", String(pid), "/T", "/F"], { windowsHide: true, timeout: 10_000 });
      return true;
    } catch {
      return false;
    }
  }
  try {
    // Harnesses are their own process group on POSIX.
    process.kill(-pid, "SIGKILL");
    return true;
  } catch (error) {
    return (error as NodeJS.ErrnoException).code === "ESRCH";
  }
}

export function exited(child: ChildProcess): Promise<number | null> {
  return new Promise((resolve) => {
    child.once("error", () => resolve(null));
    child.once("close", resolve);
  });
}
