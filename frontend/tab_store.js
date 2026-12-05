class TabStore {
  constructor() {
    this.tabs = Object.create(null);
    this.activeTabId = null;
  }

  create(id = crypto.randomUUID()) {
    if (this.tabs[id]) {
      throw new Error('Duplicate tab ID');
    }

    const tab = {
      tabId: id,
      data: {},
      config: {},
      logs: [],
      tasks: new Map(),
      views: new Map(),
      closing: false
    };

    this.tabs[id] = tab;
    this.activate(id);
    return tab;
  }

  activate(id) {
    if (!this.tabs[id] || this.tabs[id].closing) {
      throw new Error('Tab not found');
    }
    this.activeTabId = id;
  }

  async close(id, dispose) {
    if (!this.tabs[id]) {
      throw new Error('Tab not found');
    }

    const tab = this.tabs[id];
    tab.closing = true;

    try {
      await dispose(tab);
      delete this.tabs[id];

      if (this.activeTabId === id) {
        const activeTabs = Object.keys(this.tabs);
        if (activeTabs.length > 0) {
          this.activeTabId = activeTabs[0];
        } else {
          this.activeTabId = null;
        }
      }
    } catch (error) {
      console.error('Failed to close tab:', error);
      tab.closing = false;
      throw error; // Reject the close operation on dispose failure
    }
  }

  complete(id, taskId, value) {
    if (!this.tabs[id] || this.tabs[id].closing) {
      return false;
    }

    const tab = this.tabs[id];
    tab.tasks.set(taskId, {status: 'completed', result: value});
    return true;
  }
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = TabStore;
}

if (typeof globalThis !== 'undefined') {
  globalThis.TabStore = TabStore;
}
