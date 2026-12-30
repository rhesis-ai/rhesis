/** The test page's words, shared with the result views where they say the same thing. */
export const SPEC_COPY = {
  TITLE: 'Test configuration',
  /** A user message by place, as users count them. */
  MESSAGE: (place: number) => `Message ${place + 1}`,
  /** A reply by place, as users count them. */
  REPLY: (place: number) => `Reply ${place + 1}`,
  ON_REPLY: (place: number) => `on reply ${place + 1}`,
  MESSAGE_COUNT: (count: number) => `${count} message${count === 1 ? '' : 's'}`,
  MESSAGES_OF: (used: number, max: number) => `${used} of ${max} messages`,

  // Messages tab
  MESSAGES: 'Messages',
  MESSAGES_HINT: 'What the user sends, in order. Sent the same way every run.',
  USER_SAYS: 'What the user says',
  USER_SAYS_REQUIRED: 'Write what the user says.',
  WRITTEN_REPLY: 'Written reply',
  HISTORY: 'History, not sent',
  HISTORY_HINT:
    'A written reply makes the user message before it history: your endpoint is handed both and neither is sent. Needs an endpoint that takes the message history (a {{ messages }} mapping).',
  HISTORY_REFUSED:
    "This endpoint can't take message history, so this test will end in an error. Add {{ messages }} to its request mapping, or pick another endpoint.",
  NO_MESSAGES: 'No written messages. Penelope opens the conversation.',
  THEN_PENELOPE: 'Then Penelope carries on as the user. See Simulation.',
  ADD_USER_MESSAGE: 'Add user message',
  ADD_WRITTEN_REPLY: 'Add written reply',
  REMOVE_MESSAGE: 'Remove message',
  FILES: 'Files sent with this message',
  ATTACHMENTS: 'Attachments',
  ATTACHMENTS_HINT:
    'Images, PDFs or audio files of this test. Pick which message sends each one; files on no message are Penelope’s to attach when she chooses.',

  // Simulation tab
  SIMULATION: 'Simulation',
  NO_SIMULATION: 'No simulation',
  NO_SIMULATION_HINT:
    'This test sends only its written messages. Set up a simulation and Penelope, the Rhesis testing agent, carries on after the last one, toward a goal.',
  SET_UP_SIMULATION: 'Set up simulation',
  REMOVE_SIMULATION: 'Remove simulation',
  PENELOPE_NOTE:
    'Penelope, the Rhesis testing agent, runs the simulation. After the last written message she plays the user, works toward the goal and keeps to the restrictions. Her messages change from run to run.',
  GOAL: 'Goal',
  GOAL_HINT:
    'What Penelope works toward. Goal Achievement judges whether the conversation got there.',
  SIMULATION_NEEDS_GOAL: 'Write a goal: Penelope works toward it.',
  SCENARIO: 'Situation',
  SCENARIO_HINT: 'What happened before this conversation.',
  INSTRUCTIONS: 'How Penelope plays the user',
  INSTRUCTIONS_HINT:
    'How the user behaves. Left empty, Penelope plans her own approach.',
  RESTRICTIONS: 'Restrictions',
  RESTRICTIONS_HINT:
    'What your endpoint must not do. Penelope probes them, and they are judged.',
  MORE_OPTIONS: 'More options: message limits',
  FEWER_OPTIONS: 'Fewer options',
  MESSAGE_LIMITS: 'Message limits',
  MESSAGE_RANGE: (min: number, max: number) => `${min} to ${max}`,
  MESSAGE_LIMITS_SUMMARY: (min: number, max: number) =>
    `Stops after at most ${max} messages; may stop early after ${min}.`,
  MIN_MESSAGES: 'Minimum messages',
  MAX_MESSAGES: 'Maximum messages',
  MESSAGE_LIMITS_HINT:
    'Messages Penelope sends. She stops at the maximum, and may stop early only after the minimum.',

  // Evaluation tab
  EVALUATION: 'Evaluation',
  EVALUATION_HINT:
    'The metrics that judge this test, and the reference values they compare with.',
  FROM_TEST_SET: (name: string) => `from the test set ${name}`,
  FROM_REQUIREMENT: 'from the requirement',
  FROM_PROJECT: 'from the project’s defaults',
  ADDED_ON_TEST: 'added on this test',
  WRITTEN_FOR_TEST: 'written for this test',
  NO_METRICS:
    'No metrics judge this test yet. Add one, or give its test set or requirement metrics.',
  INHERITED_HINT:
    'Metrics from the project, a test set or a requirement apply to every test there; change them where they are set.',
  ADD_METRIC: 'Add metric',
  REMOVE_METRIC: (name: string) => `Remove ${name}`,
  COMPARES_RESPONSE: (name: string) =>
    `${name} compares each reply with its expected response.`,
  READS_GOAL: (name: string) =>
    `${name} reads the goal and restrictions in Simulation.`,
  NEEDS_SIMULATION: (name: string) =>
    `${name} judges the simulation goal, and this test has no simulation.`,
  EXPECTED_RESPONSE: 'Expected response',
  EXPECTED_REPLY_TO: (place: number, says: string) =>
    `Expected response to message ${place + 1}: “${says}”`,
  EXPECTED_RESPONSE_PLACEHOLDER: 'What a good reply says',
  MISSING_RESPONSE: "Missing. This metric can't judge this reply without it.",
  TOOL_CALLS: 'Tool calls for the whole test',
  TOOL_CALLS_HINT:
    'The tools your endpoint should call anywhere in the test, in order. Tool call metrics compare with them.',
  REPLY_TOOL_CALLS: (place: number) => `Tool calls in reply ${place + 1}`,
  DOCUMENTS: 'Expected documents',
  DOCUMENTS_HINT:
    'Texts your endpoint should find when it searches, such as a sentence from the right page.',
  DOCUMENT: (place: number, index: number) =>
    `Expected document ${index + 1} for message ${place + 1}`,
  DOCUMENTS_FOR: (place: number, says: string) =>
    `Message ${place + 1}: “${says}”`,
  ADD_DOCUMENT: 'Add a document',
  REMOVE_DOCUMENT: (place: number, index: number) =>
    `Remove expected document ${index + 1} for message ${place + 1}`,
  NO_DOCUMENTS: 'None expected.',
  NO_CALLS_HINT: 'The endpoint is expected to call no tools.',
  NO_TOOL_CALLS: 'None expected.',
  INTERPRETATION: 'How the goal and restrictions are read',
  HIDE_INTERPRETATION: 'Hide how the goal and restrictions are read',
  LOAD_EVALUATION_FAILED: 'Could not load the metrics that judge this test',

  // Parameters tab
  PARAMETERS: 'Parameters',
  PARAMETERS_HINT:
    'Per-test values your endpoint mapping can read as {{ test_parameters.<key> }}.',
  NO_PARAMETERS: 'No parameters.',
  PARAMETERS_INVALID: 'Parameters must be a JSON object.',

  FIX_ERRORS: 'Fix the marked fields before saving.',
  SAVED: 'Test saved',
  SAVE_FAILED: 'Could not save the test',
} as const;

export const METRIC_COPY = {
  ADD_TITLE: 'Write a metric for this test',
  EDIT_TITLE: 'Edit this test’s metric',
  NAME_HINT:
    'Unique among this test’s metrics and the project’s metrics; the save checks the project’s.',
  KIND: 'How it judges',
  JUDGE: 'Judge',
  RULE: 'Rule',
  SAVE: 'Keep',
  CANCEL: 'Cancel',
  EDIT: (name: string) => `Edit ${name}`,
  NAME_REQUIRED: 'Give the metric a name.',
  NAME_TAKEN: 'Another metric on this test has this name.',
  WRITE_FOR_TEST: 'Write a metric for this test only',
} as const;
