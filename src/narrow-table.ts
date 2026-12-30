import { css } from 'lit';

/** Lets the five-column holdings tables fit a phone without scrolling sideways. */
export const narrowTableStyles = css`
  .table-wrap { container-type: inline-size; }
  @container (max-width: 420px) {
    table { font-size: 0.72rem; }
    th { padding: 6px 3px; font-size: 0.62rem; letter-spacing: 0; }
    td { padding: 8px 3px; }
    .holding-name { flex-direction: column; align-items: flex-start; gap: 4px; }
  }
`;
