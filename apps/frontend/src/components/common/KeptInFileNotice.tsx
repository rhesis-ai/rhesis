import { Alert } from '@mui/material';
import DescriptionOutlinedIcon from '@mui/icons-material/DescriptionOutlined';
import type { WithFileAffordances } from '@/types/affordances';

/** Says which file to edit instead, on a page whose edit controls the server withheld. */
export default function KeptInFileNotice({
  subject,
  label,
}: {
  subject: WithFileAffordances | null | undefined;
  /** What the page shows, such as "test set". */
  label: string;
}) {
  const file = subject?.kept_in_file;
  if (!file) return null;
  return (
    <Alert
      severity="info"
      icon={<DescriptionOutlinedIcon fontSize="inherit" />}
      sx={{ mb: 2 }}
    >
      This {label} is managed in {file.repo ?? 'a repository'}. To change it,
      edit <strong>{file.path}</strong> there.
    </Alert>
  );
}
