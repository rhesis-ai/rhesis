import nextra from 'nextra'
import path from 'path'
import { fileURLToPath } from 'url'
import { remarkMermaid } from '@theguild/remark-mermaid'

const __filename = fileURLToPath(import.meta.url)
const __dirname = path.dirname(__filename)

const withNextra = nextra({
  mdxOptions: {
    remarkPlugins: [remarkMermaid],
  },
})

export default withNextra({
  output: 'standalone',
  outputFileTracingRoot: path.join(__dirname, '../..'),
  // next/og loads a resvg wasm blob at runtime that the tracer misses, so the
  // OG route renders in dev and 500s in the container without this.
  outputFileTracingIncludes: {
    '/api/og': ['./node_modules/next/dist/compiled/@vercel/og/**'],
  },
  async redirects() {
    const permanent = true
    return [
      { source: '/', destination: '/docs', permanent },
      {
        source: '/penelope',
        destination: '/docs/tests/conversation-simulation',
        permanent,
      },
      {
        source: '/penelope/:path*',
        destination: '/docs/tests/conversation-simulation/:path*',
        permanent,
      },
      { source: '/getting-started', destination: '/docs/getting-started', permanent },
      {
        source: '/getting-started/:path*',
        destination: '/docs/getting-started/:path*',
        permanent,
      },
      { source: '/concepts', destination: '/docs/concepts', permanent },
      { source: '/sdk/statistics', destination: '/sdk/insights', permanent },
      { source: '/docs/tasks/test-reviews', destination: '/docs/annotations', permanent },
      { source: '/product-tour', destination: '/docs/tour', permanent },
      { source: '/docs/product-tour', destination: '/docs/tour', permanent },
      { source: '/frameworks', destination: '/docs/metrics', permanent },
      { source: '/docs/frameworks', destination: '/docs/metrics', permanent },
      { source: '/docs/mcp', destination: '/docs/tools', permanent },
      { source: '/docs/mcp/:path*', destination: '/docs/tools/:path*', permanent },
      { source: '/docs/behaviors', destination: '/docs/requirements', permanent },
      { source: '/glossary/behavior', destination: '/glossary/requirement', permanent },
      { source: '/docs/metrics/metric-scope', destination: '/docs/metrics/targets', permanent },
      { source: '/glossary/metric-scope', destination: '/glossary/metric-target', permanent },
      // Agents fetch the raw markdown view, which middleware serves after redirects run
      {
        source: '/docs/metrics/metric-scope.md',
        destination: '/docs/metrics/targets.md',
        permanent,
      },
      { source: '/glossary/metric-scope.md', destination: '/glossary/metric-target.md', permanent },
      { source: '/sdk/metrics/single-turn', destination: '/sdk/metrics/judges', permanent },
      { source: '/sdk/metrics/single-turn.md', destination: '/sdk/metrics/judges.md', permanent },
      { source: '/sdk/metrics/conversational', destination: '/sdk/metrics/judges', permanent },
      {
        source: '/sdk/metrics/conversational.md',
        destination: '/sdk/metrics/judges.md',
        permanent,
      },
      { source: '/docs/test-execution', destination: '/docs/test-runs/execution', permanent },
      // Avoid clash with public/static assets under /integrations/* — only the bare path is a doc URL
      { source: '/integrations', destination: '/docs/integrations', permanent },
      { source: '/integrations/', destination: '/docs/integrations', permanent },
      {
        source: '/docs/integrations/llm-providers',
        destination: '/docs/models',
        permanent,
      },
      {
        source: '/docs/integrations/api-tokens',
        destination: '/docs/api-tokens',
        permanent,
      },
      { source: '/acknowledgments', destination: '/docs/acknowledgments', permanent },
      { source: '/deployment', destination: '/self-hosting', permanent },
      { source: '/deployment/:path*', destination: '/self-hosting/:path*', permanent },
      { source: '/docs/deployment', destination: '/self-hosting', permanent },
      {
        source: '/docs/deployment/:path*',
        destination: '/self-hosting/:path*',
        permanent,
      },
      { source: '/tracing', destination: '/docs/tracing', permanent },
      { source: '/tracing/:path*', destination: '/docs/tracing/:path*', permanent },
      {
        source: '/conversation-simulation',
        destination: '/docs/tests/conversation-simulation',
        permanent,
      },
      {
        source: '/conversation-simulation/:path*',
        destination: '/docs/tests/conversation-simulation/:path*',
        permanent,
      },
      {
        source: '/adversarial-testing',
        destination: '/docs/tests/adversarial-testing',
        permanent,
      },
      {
        source: '/adversarial-testing/:path*',
        destination: '/docs/tests/adversarial-testing/:path*',
        permanent,
      },
      {
        source: '/multimodal-testing',
        destination: '/docs/tests/multimodal-testing',
        permanent,
      },
      {
        source: '/multimodal-testing/:path*',
        destination: '/docs/tests/multimodal-testing/:path*',
        permanent,
      },
      { source: '/platform', destination: '/docs/getting-started', permanent },
      {
        source: '/platform/:path*',
        destination: '/docs/:path*',
        permanent,
      },
      { source: '/contributing', destination: '/contribute', permanent },
      { source: '/contribute/changelog', destination: '/changelog', permanent },
      {
        source: '/contribute/contributing/development-setup',
        destination: '/contribute/development-setup',
        permanent,
      },
      {
        source: '/contribute/contributing/development-setup/:path*',
        destination: '/contribute/development-setup/:path*',
        permanent,
      },
      {
        source: '/contribute/contributing/coding-standards',
        destination: '/contribute/coding-standards',
        permanent,
      },
      {
        source: '/contribute/contributing/coding-standards/:path*',
        destination: '/contribute/coding-standards/:path*',
        permanent,
      },
      {
        source: '/contribute/contributing/managing-docs',
        destination: '/contribute/managing-docs',
        permanent,
      },
      {
        source: '/contribute/contributing/managing-docs/:path*',
        destination: '/contribute/managing-docs/:path*',
        permanent,
      },
      {
        source: '/contribute/contributing',
        destination: '/contribute',
        permanent,
      },
      {
        source: '/contribute/contributing/:path*',
        destination: '/contribute/:path*',
        permanent,
      },
      { source: '/development', destination: '/contribute', permanent },
      {
        source: '/development/:path*',
        destination: '/contribute/:path*',
        permanent,
      },
      {
        source: '/docs/agent-skill/requirements',
        destination: '/docs/agent-skill/spec',
        permanent,
      },
    ]
  },
  webpack: config => {
    config.resolve.alias['@'] = path.resolve(__dirname)

    // Override @theguild/remark-mermaid/mermaid to use OUR custom wrapper
    // This ensures our theme-aware Mermaid component is used instead of the default
    const ourMermaidPath = path.resolve(__dirname, 'components/MermaidWrapper.jsx')
    config.resolve.alias['@theguild/remark-mermaid/mermaid'] = ourMermaidPath

    // Add support for .jsonl files (JSONL - JSON Lines format)
    config.module.rules.push({
      test: /\.jsonl$/,
      type: 'asset/source',
    })

    return config
  },
})
