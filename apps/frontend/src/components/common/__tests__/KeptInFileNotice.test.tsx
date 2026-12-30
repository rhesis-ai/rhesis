import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import KeptInFileNotice from '../KeptInFileNotice';

const path = '.rhesis/test-sets/plans.yaml';

describe('KeptInFileNotice', () => {
  it('names the repository and the file to edit', () => {
    render(
      <KeptInFileNotice
        subject={{ kept_in_file: { repo: 'github.com/acme/shop', path } }}
        label="test set"
      />
    );
    expect(screen.getByRole('alert')).toHaveTextContent(
      `This test set is managed in github.com/acme/shop. To change it, edit ${path} there.`
    );
  });

  it('copes with a repository that has no remote', () => {
    render(
      <KeptInFileNotice
        subject={{ kept_in_file: { repo: null, path } }}
        label="metric"
      />
    );
    expect(screen.getByRole('alert')).toHaveTextContent(
      'This metric is managed in a repository.'
    );
  });

  it.each([null, undefined, {}, { kept_in_file: null }])(
    'says nothing for one that is edited on Rhesis (%p)',
    subject => {
      const { container } = render(
        <KeptInFileNotice subject={subject} label="test" />
      );
      expect(container).toBeEmptyDOMElement();
    }
  );
});
