'use client';

import React from 'react';
import NextLink from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import Box from '@mui/material/Box';
import Typography from '@mui/material/Typography';
import Tooltip from '@mui/material/Tooltip';
import Badge from '@mui/material/Badge';
import { BORDER_RADIUS } from '@/styles/theme';
import { type NavigationPageItem } from '@/types/navigation';
import { useCan } from '@/components/common/Can';
import { useAmbientPermissions } from '@/contexts/PermissionsContext';
import { useNotifications } from '@/contexts/NotificationsContext';
import { isNotificationSection } from '@/constants/notifications';
import {
  isActive,
  collapsedNavItemSx,
  COUNT_BADGE_SX,
  NAV_FOCUS_RING_SX,
} from './sidebar-utils';
import { rem } from '@/styles/theme-constants';

interface NavItemProps {
  item: NavigationPageItem;
  collapsed: boolean;
  parentPath?: string;
}

export function NavItem({ item, collapsed, parentPath = '' }: NavItemProps) {
  const pathname = usePathname();
  const router = useRouter();
  const fullPath = parentPath
    ? `${parentPath}/${item.segment}`
    : `/${item.segment}`;
  const active = isActive(pathname, fullPath);
  const ambient = useAmbientPermissions();
  const singlePermitted = useCan(item.requiredPermission ?? '');
  const { unreadBySection } = useNotifications();
  const unread = isNotificationSection(item.segment)
    ? (unreadBySection[item.segment] ?? 0)
    : 0;

  const requiredAnyOf = item.requiredAnyOf;
  const isGated = Boolean(requiredAnyOf?.length || item.requiredPermission);

  let permitted = true;
  if (requiredAnyOf?.length) {
    permitted =
      !ambient.enabled ||
      requiredAnyOf.some(p => ambient.permitted_actions.includes(p));
  } else if (item.requiredPermission) {
    permitted = singlePermitted;
  }

  const shown = !isGated || (!ambient.loading && permitted);
  // A link only prefetches once it scrolls into view, and the sidebar scrolls.
  // Without the prefetch the route's loading view can't draw, and navigation
  // falls back to the generic spinner. Repeated on every page change: a
  // prefetch of the page being shown can be skipped, and Next ignores repeats
  // of routes it already holds.
  React.useEffect(() => {
    if (shown && !active) router.prefetch(fullPath);
  }, [shown, active, pathname, router, fullPath]);

  if (isGated) {
    // Hide the item entirely, both while the RBAC status/scope set is still
    // resolving (avoid a flash of an item the user may not be allowed to see)
    // and once resolved if denied — a denied item is not rendered at all,
    // it isn't shown locked/disabled.
    if (ambient.loading) return null;
    if (!permitted) return null;
  }

  const button = (
    <Box
      component={NextLink}
      href={fullPath}
      aria-current={active ? 'page' : undefined}
      sx={{
        display: 'flex',
        alignItems: 'center',
        ...(collapsed
          ? collapsedNavItemSx
          : {
              gap: '10px',
              px: '14px',
              // Trimmed on short viewports — see styles/nav-density.css
              py: 'var(--nav-item-pad-y)',
            }),
        borderRadius: BORDER_RADIUS.sm,
        textDecoration: 'none',
        cursor: 'pointer',
        bgcolor: active ? 'primary.dark' : 'transparent',
        ...NAV_FOCUS_RING_SX,
        // On the filled active item a primary ring wouldn't show.
        ...(active && {
          '&:focus-visible': {
            outline: '2px solid',
            outlineColor: 'primary.contrastText',
            outlineOffset: -4,
          },
        }),
        // surface2, like the sidebar's other controls: the sidebar itself is
        // surface1, so hovering to it showed nothing.
        '&:hover': {
          bgcolor: active
            ? 'primary.dark'
            : theme => theme.palette.greyscale.surface2,
        },
        transition: 'background-color 0.15s ease',
      }}
    >
      {item.icon && (
        <Box
          sx={{
            display: 'flex',
            flexShrink: 0,
            color: active
              ? 'primary.contrastText'
              : theme => theme.palette.greyscale.body,
            '& svg': { width: 24, height: 24 },
          }}
        >
          {collapsed && unread > 0 ? (
            <Badge badgeContent={unread} color="primary" max={99}>
              {item.icon}
            </Badge>
          ) : (
            item.icon
          )}
        </Box>
      )}
      {!collapsed && (
        <>
          <Typography
            sx={{
              fontSize: rem(14),
              fontWeight: active ? 600 : 400,
              lineHeight: rem(22),
              color: active
                ? 'primary.contrastText'
                : theme => theme.palette.greyscale.body,
              whiteSpace: 'nowrap',
              flex: 1,
              minWidth: 0,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
            }}
          >
            {item.title}
          </Typography>
          {unread > 0 && (
            <Box
              sx={{
                ...COUNT_BADGE_SX,
                flexShrink: 0,
                // Inverted on the active row, whose background is already
                // primary.main -- the only place this badge deviates from
                // the shared look.
                ...(active && {
                  bgcolor: 'primary.contrastText',
                  color: 'primary.main',
                }),
              }}
            >
              {unread > 99 ? '99+' : unread}
            </Box>
          )}
          {item.action && <Box sx={{ flexShrink: 0 }}>{item.action}</Box>}
        </>
      )}
    </Box>
  );

  const hasChildren = item.children && item.children.length > 0;

  const buttonNode = collapsed ? (
    <Tooltip title={item.title} placement="right">
      <Box component="span" sx={{ display: 'inline-flex' }}>
        {button}
      </Box>
    </Tooltip>
  ) : (
    button
  );

  if (!hasChildren) return buttonNode;

  return (
    <Box>
      {buttonNode}
      {!collapsed && (
        <Box
          sx={{
            pl: 2,
            display: 'flex',
            flexDirection: 'column',
            gap: '4px',
            mt: '4px',
          }}
        >
          {item.children?.map(child => (
            <NavItem
              key={child.segment}
              item={child}
              collapsed={collapsed}
              parentPath={fullPath}
            />
          ))}
        </Box>
      )}
    </Box>
  );
}

export default NavItem;
