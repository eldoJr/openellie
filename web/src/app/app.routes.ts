import { Routes } from '@angular/router';
import { authGuard } from './core/auth.guard';

export const routes: Routes = [
  {
    path: 'login',
    title: 'Sign in | openellie',
    loadComponent: () => import('./login/login').then((m) => m.Login),
  },
  {
    path: '',
    canActivate: [authGuard],
    loadComponent: () => import('./shell/shell').then((m) => m.Shell),
    children: [
      { path: '', pathMatch: 'full', redirectTo: 'chat' },
      {
        path: 'chat',
        title: 'Chat | openellie',
        loadComponent: () => import('./chat/chat').then((m) => m.Chat),
      },
      {
        path: 'status',
        title: 'Status | openellie',
        loadComponent: () => import('./status/status').then((m) => m.Status),
      },
      {
        path: 'approvals',
        title: 'Approvals | openellie',
        loadComponent: () => import('./approvals/approvals').then((m) => m.Approvals),
      },
      {
        path: 'audit',
        title: 'Audit log | openellie',
        loadComponent: () => import('./audit/audit').then((m) => m.Audit),
      },
    ],
  },
  { path: '**', redirectTo: '' },
];
