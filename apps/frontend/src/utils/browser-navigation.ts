/** Full-page navigation, including to other origins. A function so tests can mock it. */
export function navigateTo(url: string): void {
  window.location.assign(url);
}
