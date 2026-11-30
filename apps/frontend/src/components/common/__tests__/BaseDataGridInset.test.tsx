import React from 'react';
import { render } from '@testing-library/react';
import '@testing-library/jest-dom';
import {
  DataGrid,
  GRID_CHECKBOX_SELECTION_FIELD,
  type GridColDef,
} from '@mui/x-data-grid';
import { withInsetCheckboxColumn } from '../BaseDataGrid';

const columns: GridColDef[] = [
  { field: 'title', flex: 1 },
  { field: 'description', flex: 1 },
];

/**
 * BaseDataGrid's 30px edge inset targets DataGrid's markup by selector. These
 * selectors once matched nothing (rows start with a spacer, the first header
 * has no `--first` class), which left every grid at the default 10px.
 */
describe('BaseDataGrid edge inset selectors', () => {
  function renderGrid() {
    return render(
      <div style={{ width: 800 }}>
        <DataGrid
          autoHeight
          disableVirtualization
          columns={columns}
          rows={[{ id: 1, title: 'A', description: 'B' }]}
        />
      </div>
    );
  }

  it('finds the first header and the first data cell by aria-colindex', () => {
    const { container } = renderGrid();
    expect(
      container.querySelector('.MuiDataGrid-columnHeader[aria-colindex="1"]')
    ).toHaveAttribute('data-field', 'title');
    expect(
      container.querySelector('.MuiDataGrid-cell[aria-colindex="1"]')
    ).toHaveAttribute('data-field', 'title');
  });

  it('finds the last header and the last data cell', () => {
    const { container } = renderGrid();
    expect(
      container.querySelector('.MuiDataGrid-columnHeader--last')
    ).toHaveAttribute('data-field', 'description');
    expect(
      container.querySelector('.MuiDataGrid-cell:has(+ .MuiDataGrid-cellEmpty)')
    ).toHaveAttribute('data-field', 'description');
  });
});

describe('withInsetCheckboxColumn', () => {
  it('leads with a checkbox column wide enough for the inset', () => {
    const [first] = withInsetCheckboxColumn(columns, true);
    expect(first.field).toBe(GRID_CHECKBOX_SELECTION_FIELD);
    expect(first.width).toBe(60);
  });

  it('leaves the columns alone without selection', () => {
    expect(withInsetCheckboxColumn(columns, false)).toBe(columns);
  });
});
