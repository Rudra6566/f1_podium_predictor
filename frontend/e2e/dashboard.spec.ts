import { test, expect } from '@playwright/test';
import { responseFor } from '../src/test/fixtures';

test('built website reaches the real FastAPI and SQLite data', async ({ page, request }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const status = await request.get('/api/status');
  expect(status.ok()).toBeTruthy();
  const data = await status.json();
  expect(data.schema_version).toBe(2);
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'The race, through the numbers.' })).toBeVisible();
  await expect(page.getByRole('combobox', { name: 'Grand Prix' })).toBeVisible();
  await page.getByRole('button', { name: /Model insights/ }).click();
  await expect(page.getByRole('heading', { name: /Evidence behind the forecast|One model. Two outcomes/ })).toBeVisible();
  expect(errors).toEqual([]);
});

test('forecast, driver controls, history, and metrics work in the browser', async ({ page }) => {
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url());
    return route.fulfill({ json: responseFor(url.pathname + url.search) });
  });
  await page.goto('/');
  await expect(page.getByText('WINNER PICK')).toBeVisible();
  await page.getByRole('textbox', { name: 'Find a driver or team' }).fill('Ferrari');
  await expect(page.getByRole('table').getByText('Lando Norris')).toHaveCount(0);
  await expect(page.getByRole('table').getByText('Charles Leclerc')).toBeVisible();
  await page.getByRole('textbox', { name: 'Find a driver or team' }).clear();
  await page.getByRole('combobox', { name: 'First driver' }).selectOption('hamilton');
  await expect(page.getByRole('combobox', { name: 'First driver' })).toHaveValue('hamilton');
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: '../.runtime/dashboard-desktop.png', fullPage: true });
  await page.getByRole('button', { name: /Refresh data/ }).click();
  await expect(page.getByText(/Update queued/)).toBeVisible();
  await page.getByRole('button', { name: /Race history/ }).click();
  await expect(page.getByText('Winner correct')).toBeVisible();
  await page.getByRole('button', { name: /Model insights/ }).click();
  await expect(page.getByText('70.0%')).toBeVisible();
});

test('mobile dashboard has no page overflow and keeps controls usable', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url());
    return route.fulfill({ json: responseFor(url.pathname + url.search) });
  });
  await page.goto('/');
  await expect(page.getByText('WINNER PICK')).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  await page.getByRole('combobox', { name: 'Grand Prix' }).selectOption({ index: 0 });
  await expect(page.getByRole('heading', { name: 'No pre-race forecast was saved.' })).toBeVisible();
  await page.screenshot({ path: '../.runtime/dashboard-mobile.png', fullPage: true });
  await page.getByRole('button', { name: /Race history/ }).click();
  await expect(page.getByRole('heading', { name: 'Predictions, meet reality.' })).toBeVisible();
});
