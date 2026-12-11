import {
  lucideBookmark,
  lucideCalculator,
  lucideClock,
  lucideFilePen,
  lucideFileText,
  lucideFolderOpen,
  lucideGlobe,
  lucideHistory,
  lucideSearch,
  lucideTerminal,
  lucideWrench,
} from '@ng-icons/lucide';

/** Icons for every tool, registered once with provideIcons(). */
export const TOOL_ICONS = {
  lucideBookmark,
  lucideCalculator,
  lucideClock,
  lucideFilePen,
  lucideFileText,
  lucideFolderOpen,
  lucideGlobe,
  lucideHistory,
  lucideSearch,
  lucideTerminal,
  lucideWrench,
};

interface ToolInfo {
  /** Shown while the tool runs. */
  running: string;
  /** Shown after it finished. */
  done: string;
  icon: keyof typeof TOOL_ICONS;
}

const TOOLS: Record<string, ToolInfo> = {
  web_search: { running: 'Searching the web', done: 'Searched the web', icon: 'lucideSearch' },
  web_fetch: { running: 'Reading a web page', done: 'Read a web page', icon: 'lucideGlobe' },
  read_file: { running: 'Reading a file', done: 'Read a file', icon: 'lucideFileText' },
  list_files: { running: 'Listing files', done: 'Listed files', icon: 'lucideFolderOpen' },
  write_file: { running: 'Writing a file', done: 'Wrote a file', icon: 'lucideFilePen' },
  remember: { running: 'Saving a note', done: 'Saved a note', icon: 'lucideBookmark' },
  search_memory: {
    running: 'Searching earlier conversations',
    done: 'Searched earlier conversations',
    icon: 'lucideHistory',
  },
  calculate: { running: 'Calculating', done: 'Calculated', icon: 'lucideCalculator' },
  get_current_time: { running: 'Checking the time', done: 'Checked the time', icon: 'lucideClock' },
  run_python: { running: 'Running Python', done: 'Ran Python', icon: 'lucideTerminal' },
};

export function toolInfo(name: string): ToolInfo {
  return TOOLS[name] ?? { running: `Using ${name}`, done: `Used ${name}`, icon: 'lucideWrench' };
}
