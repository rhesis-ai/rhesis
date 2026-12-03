/** First part of a topic path, which is the test's category: "Safety" for "Safety/Jailbreak". */
export function categoryOfTopic(topic: string | null | undefined): string {
  return topic?.split('/')[0]?.trim() ?? '';
}
