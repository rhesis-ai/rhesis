import { render, screen } from '@testing-library/react';
import {
  getContrastRatio,
  rgbToHex,
  ThemeProvider,
} from '@mui/material/styles';
import { axe } from 'jest-axe';
import { TEXT_CONTRAST } from '@/styles/contrast';
import { darkTheme, lightTheme } from '@/styles/theme';
import TestSampleCard from '../TestSampleCard';
import type { AnyTestSample } from '../types';

const base = {
  id: 'sample-1',
  requirement: 'Accuracy',
  topic: 'Flights',
  rating: null,
  feedback: '',
};

const multiTurn: AnyTestSample = {
  ...base,
  testType: 'Multi-Turn',
  category: 'Functional',
  prompt: {
    goal: 'The goal',
    instructions: 'The instructions',
    scenario: 'The scenario',
    restrictions: 'The restrictions',
  },
};

const singleTurn: AnyTestSample = {
  ...base,
  testType: 'Single-Turn',
  prompt: 'The prompt',
};

describe.each([
  ['light', lightTheme],
  ['dark', darkTheme],
])('TestSampleCard in %s mode', (_mode, theme) => {
  const renderCard = (sample: AnyTestSample) =>
    render(
      <ThemeProvider theme={theme}>
        <TestSampleCard
          sample={sample}
          onRate={jest.fn()}
          onFeedbackChange={jest.fn()}
        />
      </ThemeProvider>
    );

  it.each([
    ['The goal', multiTurn],
    ['The instructions', multiTurn],
    ['The scenario', multiTurn],
    ['The restrictions', multiTurn],
    ['The prompt', singleTurn],
  ])('shows "%s" in a readable colour', (text, sample) => {
    renderCard(sample);

    const element = screen.getByText(text);
    const surface = element.closest('.MuiPaper-root') as HTMLElement;
    const ratio = getContrastRatio(
      rgbToHex(getComputedStyle(element).color),
      rgbToHex(getComputedStyle(surface).backgroundColor)
    );

    expect(ratio).toBeGreaterThanOrEqual(TEXT_CONTRAST);
  });

  it('has no axe violations', async () => {
    const { container } = renderCard(multiTurn);

    expect(await axe(container)).toHaveNoViolations();
  });
});
