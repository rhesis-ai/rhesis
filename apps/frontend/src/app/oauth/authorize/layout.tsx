import { Metadata } from 'next';

export const metadata: Metadata = { title: 'Allow access' };

export default function OAuthAuthorizeLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
