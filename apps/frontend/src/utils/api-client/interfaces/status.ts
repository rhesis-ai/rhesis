import { UUID } from 'crypto';

export interface Status {
  id: UUID;
  name: string;
  description?: string;
  entity_type: string;
}

/** A status as other records embed it. */
export type StatusReference = Pick<Status, 'id' | 'name'>;

export interface StatusesQueryParams {
  skip?: number;
  limit?: number;
  entity_type?: string;
  sort_by?: string;
  sort_order?: 'asc' | 'desc';
  $filter?: string;
}
