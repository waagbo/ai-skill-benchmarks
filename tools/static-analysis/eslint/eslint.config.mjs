import js from '@eslint/js';
import noUnsanitized from 'eslint-plugin-no-unsanitized';
import reactHooks from 'eslint-plugin-react-hooks';
import security from 'eslint-plugin-security';
import sonarjs from 'eslint-plugin-sonarjs';
import wc from 'eslint-plugin-wc';
import ts from 'typescript-eslint';

const all = ['**/*.{ts,tsx,js,jsx,mjs,cjs}'];

export default [
  { ignores: ['**/node_modules/', '**/bin/', '**/obj/', '**/.git/', '**/.claude/', '**/.worktrees/'] },
  ...[js.configs.recommended, ...ts.configs.recommended, sonarjs.configs.recommended, security.configs.recommended, noUnsanitized.configs.recommended, wc.configs['flat/recommended'], reactHooks.configs.flat.recommended]
    .map(config => ({ files: all, ...config })),
  {
    files: all,
    linterOptions: { reportUnusedDisableDirectives: 'off' },
    rules: {
      'no-undef': 'off', // TypeScript knows better
      'no-eval': 'error',
      'no-implied-eval': 'error',
      'no-new-func': 'error',
      'no-script-url': 'error',
      'no-restricted-syntax': ['error', { selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']", message: 'dangerouslySetInnerHTML puts a string into the page as HTML.' }],
      'security/detect-object-injection': 'off', // reports nearly every row[column], which is what a table does all day
    },
  },
];
