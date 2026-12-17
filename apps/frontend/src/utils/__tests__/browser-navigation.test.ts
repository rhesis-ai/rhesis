import { isSafeRedirect, navigateTo } from '../browser-navigation';

describe('isSafeRedirect', () => {
  it.each([
    'https://tools.example/callback?code=1',
    'http://127.0.0.1:53682/callback',
    'http://localhost:8080/platform/cloud_link/callback',
    'http://[::1]:9/cb',
    'http://[::1]:53682/callback?code=1&state=x',
  ])('allows %s', url => {
    expect(isSafeRedirect(url)).toBe(true);
  });

  it.each([
    'javascript:alert(1)',
    'JAVASCRIPT:alert(1)',
    'data:text/html,hi',
    'cursor://anysphere.cursor/oauth',
    'http://evil.example/cb',
    'http://[::2]:9/cb',
    'https://user:pw@tools.example/cb',
    '/relative',
    '',
  ])('refuses %s', url => {
    expect(isSafeRedirect(url)).toBe(false);
  });
});

describe('navigateTo', () => {
  it('stays put for an unsafe URL', () => {
    expect(navigateTo('javascript:alert(1)')).toBe(false);
  });
});
