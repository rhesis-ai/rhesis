import { render, screen } from '@testing-library/react';
import ModelSelector from '../ModelSelector';

jest.mock('@/hooks/useModels', () => ({
  useModels: () => ({ data: [], isLoading: false }),
}));
jest.mock('@/contexts/FeaturesContext', () => ({
  useDefaultModelLabel: (purpose?: string) =>
    purpose ? `Default model · openai/${purpose}` : 'Default model',
}));

describe('ModelSelector', () => {
  it.each(['generation', 'evaluation', 'execution'] as const)(
    'names the default %s model, in either style',
    purpose => {
      const props = { value: '', onChange: jest.fn(), label: 'Model', purpose };
      const { rerender } = render(<ModelSelector {...props} />);
      const name = `Default model · openai/${purpose}`;
      expect(screen.getByText(name)).toBeInTheDocument();
      rerender(<ModelSelector {...props} compact />);
      expect(screen.getByText(name)).toBeInTheDocument();
    }
  );
});
