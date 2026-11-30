import SmartToyIcon from '@mui/icons-material/SmartToyOutlined';
import AutoAwesomeIcon from '@mui/icons-material/AutoAwesomeOutlined';
import BuildIcon from '@mui/icons-material/BuildOutlined';
import SearchIcon from '@mui/icons-material/SearchOutlined';
import ExtensionIcon from '@mui/icons-material/ExtensionOutlined';
import StorageIcon from '@mui/icons-material/StorageOutlined';
import HttpIcon from '@mui/icons-material/HttpOutlined';
import CodeIcon from '@mui/icons-material/CodeOutlined';
import CircleIcon from '@mui/icons-material/CircleOutlined';
import SwapHorizIcon from '@mui/icons-material/SwapHorizOutlined';

/**
 * Semantic Layer Icon Mapping
 * Maps span name patterns to Material-UI icons
 * Based on Rhesis AI Semantic Layer specification
 */
export const SEMANTIC_LAYER_ICONS = {
  // AI Operations (from semantic layer)
  'ai.llm.invoke': AutoAwesomeIcon, // LLM invocations
  'ai.tool.invoke': BuildIcon, // Tool/function calls
  'ai.retrieval': SearchIcon, // Vector store queries
  'ai.embedding': ExtensionIcon, // Embedding generation

  // Agent Operations (framework-agnostic agent tracing)
  'ai.agent.invoke': SmartToyIcon, // Agent execution
  'ai.agent.handoff': SwapHorizIcon, // Control transfer between agents

  // Common patterns
  'function.': CodeIcon, // Generic function calls
  'db.': StorageIcon, // Database operations
  'http.': HttpIcon, // HTTP requests

  // Default
  // Neutral, so unknown spans don't look like function calls.
  default: CircleIcon,
} as const;

/**
 * Semantic Layer Color Mapping
 * Maps span types to vibrant, theme-compatible colors
 * Uses MUI color palette for better theme integration
 */
export const SEMANTIC_LAYER_COLORS = {
  'ai.llm.invoke': 'success.main', // Green - AI/LLM (vibrant)
  // Neutral, not warning.main: warning means "needs attention", and a tool call doesn't.
  'ai.tool.invoke': 'greyscale.subtitle',
  'ai.retrieval': 'info.main', // Blue - Search/Retrieval (vibrant)
  'ai.embedding': 'secondary.main', // Purple - Embeddings (vibrant)
  'ai.agent.invoke': 'info.dark', // Dark Blue - Agent execution
  'ai.agent.handoff': 'secondary.dark', // Dark Purple - Agent handoff
  'function.': 'primary.main', // Primary Blue - Functions (vibrant)
  'db.': 'warning.dark', // Dark Orange - Database (distinct from tools)
  'http.': 'secondary.light', // Light Purple - HTTP (distinct from embeddings)
  error: 'error.main', // Red - Errors (theme-aware)
  default: 'text.secondary', // Grey - Default (theme-aware)
} as const;
