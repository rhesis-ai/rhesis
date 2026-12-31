'use client';

import * as React from 'react';
import dynamic from 'next/dynamic';
import Box from '@mui/material/Box';
import CircularProgress from '@mui/material/CircularProgress';
import { useTheme } from '@mui/material/styles';
import type { OnMount } from '@monaco-editor/react';
import EditorKeyboardHint from '@/components/common/EditorKeyboardHint';
import { useAccessibilityMode } from '@/hooks/useAccessibilityMode';
import { BORDER_RADIUS, CODE_FONT_SIZE } from '@/styles/theme-constants';

const EDITOR_HEIGHT = 45;
const READ_ONLY_HEIGHT = 30;
const MARKER_OWNER = 'rhesis-code-metric';

const Editor = dynamic(() => import('@monaco-editor/react'), {
  ssr: false,
  loading: () => (
    <Box sx={{ display: 'flex', justifyContent: 'center', p: 4 }}>
      <CircularProgress size={20} aria-label="Loading editor" />
    </Box>
  ),
});

export interface CodeProblem {
  line: number;
  message: string;
}

interface PythonEditorProps {
  value: string;
  onChange?: (value: string) => void;
  readOnly?: boolean;
  /** No typing for now, such as while AI writes the code. */
  locked?: boolean;
  invalid?: boolean;
  /** Id of the element that describes the field, such as its error. */
  describedBy?: string;
  /** An error to underline in the code. */
  problem?: CodeProblem | null;
}

/** The code of a metric: Python, with line numbers and the line an error is on. */
export default function PythonEditor({
  value,
  onChange,
  readOnly = false,
  locked = false,
  invalid = false,
  describedBy,
  problem = null,
}: PythonEditorProps) {
  const theme = useTheme();
  const accessibilityMode = useAccessibilityMode();
  const mounted = React.useRef<Parameters<OnMount> | null>(null);

  // Texts typed here that `value` hasn't caught up with. While someone types, an older
  // one comes back as `value`, and writing it into the editor would drop the newer keys.
  const typed = React.useRef<string[]>([]);
  const applying = React.useRef(false);
  const latest = React.useRef({ value, onChange });
  latest.current = { value, onChange };

  /** Put a value from outside, such as code AI wrote, into the editor. */
  const applyValue = React.useCallback(() => {
    const editor = mounted.current?.[0];
    const model = editor?.getModel();
    if (!editor || !model) return;
    const next = latest.current.value;
    const echo = typed.current.lastIndexOf(next);
    if (echo >= 0) {
      typed.current.splice(0, echo + 1);
      return;
    }
    if (model.getValue() === next) return;
    typed.current = [];
    applying.current = true;
    if (readOnly) {
      model.setValue(next);
    } else {
      // An edit, so that undo brings the previous code back.
      // A locked editor ignores edits, and may not be unlocked yet.
      editor.updateOptions({ readOnly: false });
      editor.pushUndoStop();
      editor.executeEdits('value', [
        { range: model.getFullModelRange(), text: next },
      ]);
      editor.pushUndoStop();
    }
    applying.current = false;
  }, [readOnly]);
  React.useEffect(applyValue, [applyValue, value]);

  const decorate = React.useCallback(() => {
    if (!mounted.current) return;
    const [editor, monaco] = mounted.current;
    const textarea = editor.getDomNode()?.querySelector('textarea');
    // Monaco has no options for these.
    textarea?.setAttribute('aria-invalid', String(invalid));
    if (describedBy) textarea?.setAttribute('aria-describedby', describedBy);
    else textarea?.removeAttribute('aria-describedby');

    const model = editor.getModel();
    if (!model) return;
    const inside = problem && problem.line <= model.getLineCount();
    monaco.editor.setModelMarkers(
      model,
      MARKER_OWNER,
      inside
        ? [
            {
              severity: monaco.MarkerSeverity.Error,
              message: problem.message,
              startLineNumber: problem.line,
              endLineNumber: problem.line,
              startColumn: 1,
              endColumn: model.getLineMaxColumn(problem.line),
            },
          ]
        : []
    );
  }, [invalid, describedBy, problem]);

  React.useEffect(decorate, [decorate]);

  const height = theme.spacing(readOnly ? READ_ONLY_HEIGHT : EDITOR_HEIGHT);
  return (
    <>
      <Box
        sx={{
          height,
          border: 1,
          borderColor: invalid ? 'error.main' : 'divider',
          borderRadius: BORDER_RADIUS.sm,
          overflow: 'hidden',
        }}
      >
        <Editor
          height={height}
          defaultLanguage="python"
          theme={theme.palette.mode === 'dark' ? 'vs-dark' : 'light'}
          defaultValue={value}
          onMount={(editor, monaco) => {
            mounted.current = [editor, monaco];
            applyValue();
            // Not the `onChange` prop: that one is attached again on every render, and
            // a key pressed in between is missed.
            editor.onDidChangeModelContent(() => {
              if (applying.current) return;
              const text = editor.getValue();
              typed.current.push(text);
              latest.current.onChange?.(text);
            });
            decorate();
          }}
          options={{
            readOnly: readOnly || locked,
            ariaLabel: 'Python code',
            minimap: { enabled: false },
            scrollBeyondLastLine: false,
            fontSize: CODE_FONT_SIZE,
            tabSize: 4,
            insertSpaces: true,
            automaticLayout: true,
            wordWrap: 'on',
            padding: { top: 8, bottom: 8 },
            tabFocusMode: readOnly || accessibilityMode,
          }}
        />
      </Box>
      {!readOnly && <EditorKeyboardHint />}
    </>
  );
}
