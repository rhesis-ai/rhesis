'use client'

import React from 'react'
import QuizOutlined from '@mui/icons-material/QuizOutlined'
import ViewListOutlined from '@mui/icons-material/ViewListOutlined'
import RuleOutlined from '@mui/icons-material/RuleOutlined'
import AnalyticsOutlined from '@mui/icons-material/AnalyticsOutlined'
import HubOutlined from '@mui/icons-material/HubOutlined'
import CloudOutlined from '@mui/icons-material/CloudOutlined'
import IntegrationInstructionsOutlined from '@mui/icons-material/IntegrationInstructionsOutlined'
import PlayCircleOutlined from '@mui/icons-material/PlayCircleOutlined'
import BarChartOutlined from '@mui/icons-material/BarChartOutlined'
import CenterFocusStrongOutlined from '@mui/icons-material/CenterFocusStrongOutlined'
import AccountTreeOutlined from '@mui/icons-material/AccountTreeOutlined'
import { InfoCard } from './InfoCard'

const ZoneHeader = ({ title, subtitle }) => (
  <div style={{ marginBottom: '0.75rem' }}>
    <div
      style={{
        fontSize: '0.75rem',
        fontWeight: 700,
        letterSpacing: '0.08em',
        textTransform: 'uppercase',
        color: 'var(--accent-color, var(--rh-blue-text))',
        fontFamily: 'var(--rh-font-display)',
      }}
    >
      {title}
    </div>
    {subtitle ? (
      <div
        style={{
          fontSize: '0.8125rem',
          color: 'var(--text-secondary, var(--rh-text-secondary))',
          marginTop: '0.15rem',
        }}
      >
        {subtitle}
      </div>
    ) : null}
  </div>
)

const SubsectionLabel = ({ children }) => (
  <div
    style={{
      fontSize: '0.8125rem',
      fontWeight: 600,
      color: 'var(--text-primary, var(--rh-text))',
      margin: '0.75rem 0 0.5rem',
      fontFamily: 'var(--rh-font-display)',
    }}
  >
    {children}
  </div>
)

const FlowArrow = ({ direction = 'right', fullWidth = false }) => (
  <div
    aria-hidden="true"
    style={{
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      color: 'var(--text-tertiary, var(--rh-text-muted))',
      fontSize: direction === 'down' ? '2rem' : '1.5rem',
      padding: direction === 'down' ? '0.25rem 0' : '0 0.5rem',
      flexShrink: 0,
      width: fullWidth ? '100%' : 'auto',
    }}
  >
    {direction === 'down' ? '↓' : '→'}
  </div>
)

const cardGridStyle = {
  display: 'grid',
  gridTemplateColumns: '1fr',
  gap: '0.5rem',
}

export const PlatformStructureMap = () => {
  const zoneStyle = {
    padding: '0.75rem',
    border: '1px solid var(--border-color, var(--rh-border))',
    borderRadius: '0.75rem',
    backgroundColor: 'var(--nextra-bg, #fafafa)',
  }

  const columnStyle = {
    display: 'flex',
    flexDirection: 'column',
    gap: '0.5rem',
  }

  const twoColStyle = {
    display: 'grid',
    gridTemplateColumns: 'repeat(auto-fit, minmax(min(200px, 100%), 1fr))',
    gap: '0.75rem',
  }

  return (
    <div
      style={{ margin: '1rem 0', maxWidth: '900px' }}
      className="not-prose rhesis-platform-structure"
    >
      <div style={columnStyle}>
        {/* Setup zone */}
        <div style={zoneStyle}>
          <ZoneHeader title="Setup" subtitle="Configure before you run" />
          <div style={twoColStyle}>
            <div>
              <SubsectionLabel>What to test</SubsectionLabel>
              <div style={cardGridStyle}>
                <InfoCard
                  icon={QuizOutlined}
                  title="Test"
                  description="What the user says, turn by turn, what should come back, and an optional simulation."
                  link="/docs/tests"
                />
                <InfoCard
                  icon={ViewListOutlined}
                  title="Test set"
                  description="Batch of tests for a run. A test can belong to many sets."
                  link="/docs/tests/test-sets"
                />
              </div>
            </div>
            <div>
              <SubsectionLabel>How to measure</SubsectionLabel>
              <div style={cardGridStyle}>
                <InfoCard
                  icon={RuleOutlined}
                  title="Requirement"
                  description="What good looks like. Defaults: Reliability, Robustness, Compliance."
                  link="/docs/requirements"
                />
                <InfoCard
                  icon={AnalyticsOutlined}
                  title="Metric"
                  description="A judge or rule on the project, a requirement, a test set or one test."
                  link="/docs/metrics"
                />
                <InfoCard
                  icon={CenterFocusStrongOutlined}
                  title="Target"
                  description="The conversation, turn, or spans a metric judges."
                  link="/docs/metrics/targets"
                />
              </div>
            </div>
          </div>
        </div>

        <FlowArrow direction="down" fullWidth />

        {/* Your application zone */}
        <div style={zoneStyle}>
          <ZoneHeader title="Your application" subtitle="System under test" />
          <InfoCard
            icon={HubOutlined}
            title="Endpoint"
            description="How Rhesis reaches your app. Sends input, receives output for evaluation."
            link="/docs/endpoints"
          />
          <div
            style={{
              marginTop: '0.75rem',
              paddingTop: '0.75rem',
              borderTop: '1px solid var(--border-color, var(--rh-border))',
            }}
          >
            <SubsectionLabel style={{ marginTop: 0 }}>Connection options</SubsectionLabel>
            <div
              style={{
                ...cardGridStyle,
                gridTemplateColumns: 'repeat(auto-fit, minmax(min(200px, 100%), 1fr))',
              }}
            >
              <InfoCard
                icon={CloudOutlined}
                title="REST API"
                description="HTTP endpoint with URL and UI mapping."
                link="/docs/endpoints"
              />
              <InfoCard
                icon={IntegrationInstructionsOutlined}
                title="SDK Connector"
                description="@endpoint on your function, invoked over WebSocket."
                link="/sdk/connector"
              />
            </div>
          </div>
        </div>

        <FlowArrow direction="down" fullWidth />

        {/* Results zone */}
        <div style={zoneStyle}>
          <ZoneHeader title="Results" subtitle="From a test run, or from production traffic" />
          <div style={twoColStyle}>
            <InfoCard
              icon={PlayCircleOutlined}
              title="Test run"
              description="A test set run against an endpoint, or stored traces judged again."
              link="/docs/runs"
            />
            <InfoCard
              icon={BarChartOutlined}
              title="Results overview"
              description="Dashboard across runs: trends, pass rates by requirement."
              link="/docs/results-overview"
            />
            <InfoCard
              icon={AccountTreeOutlined}
              title="Trace"
              description="One request your app handled, step by step. Metrics judge its spans."
              link="/docs/metrics/trace-metrics"
            />
          </div>
        </div>
      </div>

      <p
        style={{
          margin: '0.75rem 0 0',
          fontSize: '0.8125rem',
          color: 'var(--text-secondary, var(--rh-text-secondary))',
          lineHeight: 1.5,
        }}
      >
        Solid flow: test set → endpoint → test run. Metrics score each unit their target picks, in a
        test run and in the traces production sends.
      </p>
    </div>
  )
}

export default PlatformStructureMap
