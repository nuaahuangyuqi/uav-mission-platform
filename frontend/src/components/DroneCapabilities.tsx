import type { Drone } from '../types';
import { nativeSkills } from '../utils/labels';

export default function DroneCapabilities({ drone }: { drone: Drone }) {
  const skills = nativeSkills(drone);
  return <span className="capabilities">
    <span className="capability-group"><small>载荷</small>{drone.payloads.length ? drone.payloads.map(payload =>
      <span className="pill" key={payload}>{payload}</span>) : <small>无</small>}</span>
    {!!skills.length && <span className="capability-group"><small>原生能力</small>{skills.map(skill =>
      <span className="pill native" key={skill}>{skill}</span>)}</span>}
  </span>;
}
