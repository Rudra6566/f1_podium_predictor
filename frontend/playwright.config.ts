import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  timeout: 30000,
  use: {
    baseURL: 'http://127.0.0.1:8765',
    channel: process.platform === 'win32' ? 'chrome' : undefined,
    headless: true,
    timezoneId: 'Asia/Kolkata',
    viewport: { width: 1440, height: 1000 },
    trace: 'retain-on-failure',
  },
  webServer: {
    command: process.platform === 'win32'
      ? '..\\.venv\\Scripts\\python.exe -m f1_predictor --data-dir ..\\.runtime serve --port 8765 --no-updates'
      : '../.venv/bin/python -m f1_predictor --data-dir ../.runtime serve --port 8765 --no-updates',
    url: 'http://127.0.0.1:8765/api/health',
    reuseExistingServer: false,
    timeout: 30000,
  },
});
