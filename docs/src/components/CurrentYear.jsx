'use client'

import { useEffect, useState } from 'react'

/**
 * The current year, corrected in the browser.
 *
 * Pages here are prerendered, so a year computed while rendering is the year the site
 * was built: it goes stale on 1 January and stays wrong until the next deploy. Render
 * the build year first, so the markup is right for crawlers and for readers without
 * JS, then replace it once mounted. Computing it during the render instead would
 * disagree with the prerendered HTML and trip a hydration mismatch, on exactly the
 * days this is meant to get right.
 */
export function CurrentYear({ buildYear }) {
  const [year, setYear] = useState(buildYear)

  useEffect(() => setYear(new Date().getFullYear()), [])

  return <>{year}</>
}
