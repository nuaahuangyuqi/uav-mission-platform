import type { DrawerLocation } from '../components/MissionDrawer';
import type { Drone, Issue, Selection, SpatialTaskItem } from '../types';

type IssueDestination = DrawerLocation | { section: 'site'; field?: string };
function matches(location: string, id: string) {
  return !!id && (location === id || location.startsWith(id + '.') || location.startsWith(id + '['));
}

export function locateIssue(issue: Issue, items: SpatialTaskItem[], drones: Drone[], selectedIds: string[], monitors: Selection[]) {
  const location = issue.location.replace(/^body\./, '');
  const parts = location.replace(/\[(\d+)\]/g, '.$1').split('.');
  const [root, field] = parts;
  const item = items.filter(entry => matches(location, entry.item_id)).sort((a, b) => b.item_id.length - a.item_id.length)[0];
  const droneId = [...new Set([...drones.map(drone => drone.drone_id), ...selectedIds])]
    .filter(id => matches(location, id)).sort((a, b) => b.length - a.length)[0];
  let destination: IssueDestination;
  if (item || root === 'items') destination = { section: 'task' };
  else if (droneId || root === 'assigned_drone_ids' || root === 'drone_ids') {
    destination = { section: 'fleet', fieldId: droneId && 'fleet-' + droneId };
  } else if (root === 'frame') destination = { section: 'site', field: field ?? 'airspace' };
  else if (['task', 'task_config', 'task_plugin_id'].includes(root)) {
    destination = { section: 'task', fieldId: field && 'task-config_' + parts.slice(1).join('_') };
  } else if (['planner', 'planner_config', 'planner_plugin_id'].includes(root)) {
    destination = { section: 'planner', fieldId: field && 'planner-config_' + parts.slice(1).join('_') };
  } else if (root === 'monitors') {
    const plugin = monitors[Number(field)];
    const fields = parts.slice(parts[2] === 'config' ? 3 : 2);
    destination = { section: 'monitor', fieldId: plugin && (fields.length && fields[0] !== 'plugin_id'
      ? 'monitor-' + plugin.plugin_id + '_' + fields.join('_') : 'monitor-switch-' + plugin.plugin_id) };
  } else if (['MISSING_SKILL', 'MISSING_PAYLOAD', 'NO_AVAILABLE_DRONES'].includes(issue.code)) {
    destination = { section: 'fleet' };
  } else destination = { section: 'task' };
  const indexedItem = root === 'items' && /^\d+$/.test(field) ? items[Number(field)] : undefined;
  const indexedDrone = root === 'drone_ids' && /^\d+$/.test(field) ? selectedIds[Number(field)] : undefined;
  if (indexedDrone) destination = { section: 'fleet', fieldId: 'fleet-' + indexedDrone };
  return { destination, item: item ?? indexedItem, droneId: droneId ?? indexedDrone };
}
