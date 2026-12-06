"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import "leaflet.markercluster";
import "leaflet/dist/leaflet.css";
import type { MultiLineString, MultiPolygon } from "geojson";
import { formatAttendanceDate } from "../lib/attendanceDate";
import { statusLabel, type Opportunity } from "../lib/opportunities";
import { createClient } from "../lib/supabase/client";
import basemap from "../lib/triangleBasemap.json";
import styles from "./OpportunityMap.module.css";

type Coordinates = [number, number];
type Locations = Record<string, Coordinates>;
type Pin = {
  key: string;
  name: string;
  point: Coordinates;
  town: boolean;
  items: Opportunity[];
};

export type OpportunityMapProps = {
  items: Opportunity[];
  visible: Opportunity[];
  member: boolean;
  onViewDetails: (item: Opportunity) => void;
  joinHref: (id: string) => string;
  onShowList: () => void;
};

const triangleBounds = basemap.bounds as [Coordinates, Coordinates];
const overview: [Coordinates, Coordinates] = [[35.67, -79.22], [36.08, -78.43]];
const placeKey = (name: string) => name.toLowerCase().replace(/[^a-z0-9]/g, "");
const towns = new Map(Object.entries(basemap.places).map(([name, center]) => [placeKey(name), center as Coordinates]));
const labels = ["Durham", "Raleigh", "Chapel Hill", "Cary", "Pittsboro", "Wake Forest", "Clayton", "Apex", "Holly Springs", "Fuquay-Varina", "Garner", "Knightdale", "Rolesville", "Morrisville", "Carrboro", "Hillsborough", "Wendell", "Zebulon"];

function groupPins(items: Opportunity[], locations: Locations) {
  const pins = new Map<string, Pin>();
  const unmapped: Opportunity[] = [];
  for (const item of items) {
    const townKey = placeKey(item.city);
    const venuePoint = item.access !== "preview" ? locations[item.id] : undefined;
    const point = venuePoint ?? (item.state.trim().toUpperCase() === "NC" ? towns.get(townKey) : undefined);
    if (!point) {
      unmapped.push(item);
      continue;
    }
    const key = venuePoint ? `venue:${point[0]},${point[1]}` : `town:${townKey}`;
    const pin = pins.get(key);
    if (pin) pin.items.push(item);
    else pins.set(key, { key, point, name: venuePoint ? item.venue : item.city, town: !venuePoint, items: [item] });
  }
  return { pins, unmapped };
}

function OpportunityMapEntries({ items, onViewDetails, joinHref }: Pick<OpportunityMapProps, "items" | "onViewDetails" | "joinHref">) {
  return <ul className="mt-1 divide-y divide-[#252521]/15">
    {items.map(item => <li key={item.id} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-2">
      <div className="min-w-0 py-1">
        <p className="break-words font-semibold text-[#252521]">{item.title}</p>
        <p className="text-xs text-[#55554E]">
          {item.schedule_type === "rolling_market" ? "Ongoing · " : item.starts_on ? `${formatAttendanceDate(item.starts_on)} · ` : ""}
          {statusLabel(item.effective_status)}
        </p>
      </div>
      {item.access === "preview" ? <Link href={joinHref(item.id)} className="inline-flex min-h-11 items-center text-sm font-semibold text-[#07472B] underline" aria-label={`Unlock details for ${item.title}`}>
        Unlock details
      </Link> : <button type="button" aria-haspopup="dialog" onClick={() => onViewDetails(item)} className="min-h-11 text-sm font-semibold text-[#07472B] underline" aria-label={`View details for ${item.title}`}>
        View details
      </button>}
    </li>)}
  </ul>;
}

export default function OpportunityMap({ items, visible, member, onViewDetails, joinHref, onShowList }: OpportunityMapProps) {
  const frame = useRef<HTMLDivElement>(null);
  const current = useRef<{ map: L.Map; markers: L.MarkerClusterGroup } | null>(null);
  const panel = useRef<HTMLHeadingElement>(null);
  const [locations, setLocations] = useState<Locations>({});
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const { pins, unmapped } = useMemo(() => groupPins(visible, member ? locations : {}), [visible, member, locations]);
  const selected = selectedKey ? pins.get(selectedKey) : undefined;
  const coverage = useMemo(() => [...pins.keys()].sort().join("|"), [pins]);
  const previousCoverage = useRef<string | null>(null);

  useEffect(() => {
    if (!member) return;
    const ids = items.filter(item => item.access !== "preview").map(item => item.id);
    if (!ids.length) return;
    const client = createClient();
    const controller = new AbortController();
    const requests = [];
    for (let offset = 0; offset < ids.length; offset += 100) {
      requests.push(client.rpc("btb_opportunity_map_locations", { p_ids: ids.slice(offset, offset + 100) }).abortSignal(controller.signal));
    }
    void Promise.all(requests).then(results => {
      if (!controller.signal.aborted) {
        setLocations(Object.assign({}, ...results.filter(result => !result.error).map(result => result.data)) as Locations);
      }
    }).catch(() => { /* Town markers stay available during a location lookup outage. */ });
    return () => controller.abort();
  }, [items, member]);

  useEffect(() => {
    if (!frame.current) return;
    const map = L.map(frame.current, {
      maxBounds: triangleBounds, maxBoundsViscosity: 1, minZoom: 8, maxZoom: 15,
      zoomSnap: 0.25, scrollWheelZoom: false, zoomControl: false, attributionControl: false,
      preferCanvas: true, zoomAnimation: false,
    });
    map.fitBounds(overview);
    L.control.zoom({ position: "topright" }).addTo(map);
    const layers = basemap.layers;
    L.geoJSON(layers.water as MultiPolygon, { style: { stroke: false, fillColor: "#ACC9CB", fillOpacity: 0.86 }, interactive: false }).addTo(map);
    L.geoJSON(layers.secondary as MultiLineString, { style: { color: "#C5BB9E", weight: 1.3, opacity: 0.73 }, interactive: false }).addTo(map);
    L.geoJSON(layers.primary as MultiLineString, { style: { color: "#B2976D", weight: 2.5, opacity: 0.9 }, interactive: false }).addTo(map);
    for (const name of labels) {
      const point = towns.get(placeKey(name));
      if (!point) continue;
      const label = document.createElement("span");
      label.textContent = name;
      L.marker(point, {
        interactive: false, keyboard: false, zIndexOffset: -1000,
        icon: L.divIcon({ html: label, className: styles.placeLabel, iconSize: [0, 0], iconAnchor: [0, -13] }),
      }).addTo(map);
    }
    const markers = L.markerClusterGroup({
      animate: false, showCoverageOnHover: false, maxClusterRadius: 35, disableClusteringAtZoom: 14,
      iconCreateFunction: cluster => {
        const count = cluster.getChildCount();
        return L.divIcon({ className: styles.cluster, iconSize: [40, 40],
          html: `<span>${count}<span class="sr-only"> nearby locations. Zoom in.</span></span>` });
      },
    });
    map.addLayer(markers);
    current.current = { map, markers };
    const resize = new ResizeObserver(() => map.invalidateSize({ pan: false }));
    resize.observe(frame.current);
    return () => {
      resize.disconnect();
      map.remove();
      current.current = null;
      previousCoverage.current = null;
    };
  }, []);

  useEffect(() => {
    if (!current.current) return;
    const { map, markers } = current.current;
    markers.clearLayers();
    for (const pin of pins.values()) {
      const count = pin.items.length;
      const label = `${pin.name}${pin.town ? " area" : ""}, ${count} ${count === 1 ? "opportunity" : "opportunities"}`;
      const marker = L.marker(pin.point, {
        icon: L.divIcon({ className: `${styles.pin} ${pin.town ? styles.town : ""}`, iconSize: [40, 40], html: `<span>${count}</span>` }),
      });
      // Use only titles already present in the filtered, access-scoped list.
      // Keep dense town/venue pins readable; clicking still shows every entry.
      const titles = [...new Set(pin.items.map(item => item.title))];
      const shownTitles = titles.slice(0, 4);
      const remaining = titles.length - shownTitles.length;
      const extra = remaining > 0 ? `+ ${remaining} more — select pin to view all` : "";
      marker.on("add", () => marker.getElement()?.setAttribute("aria-label",
        [...shownTitles, extra, label].filter(Boolean).join("; ")));
      const tooltip = document.createElement("div");
      tooltip.className = "whitespace-normal break-words";
      // Leaflet positions its tooltip absolutely; max-width alone can shrink
      // the content to a narrow column. Set an explicit, responsive width.
      tooltip.style.width = "min(340px, 70vw)";
      for (const title of shownTitles) {
        const name = document.createElement("div");
        name.className = "font-semibold text-[#07472B]";
        name.textContent = title;
        tooltip.appendChild(name);
      }
      if (extra) {
        const more = document.createElement("div");
        more.className = "mt-1 text-[#55554E]";
        more.textContent = extra;
        tooltip.appendChild(more);
      }
      const location = document.createElement("div");
      location.className = "mt-1 border-t border-[#252521]/15 pt-1 text-[#55554E]";
      location.textContent = label;
      tooltip.appendChild(location);
      marker.bindTooltip(tooltip, { direction: "top", offset: [0, -15] });
      marker.on("click", () => {
        if (count === 1 && pin.items[0].access !== "preview" && !pin.town) {
          onViewDetails(pin.items[0]);
        } else {
          if (panel.current?.dataset.pin === pin.key) panel.current.focus();
          setSelectedKey(pin.key);
        }
      });
      markers.addLayer(marker);
    }
    if (previousCoverage.current !== coverage) {
      const points = [...pins.values()].map(pin => pin.point);
      map.fitBounds(points.length > 0 ? points : overview, { padding: [43, 43], maxZoom: 11.5, animate: false });
      previousCoverage.current = coverage;
    }
  }, [pins, coverage, onViewDetails]);

  useEffect(() => {
    if (selectedKey) panel.current?.focus();
  }, [selectedKey]);

  return <section className="mt-4" aria-label="Opportunity map">
    <div className="isolate overflow-hidden rounded-sm border border-[#252521]/25 bg-[#F4F0E6]">
      <div ref={frame} aria-label="Interactive map of opportunities in the Triangle" className={styles.frame} />
      <div className="flex flex-wrap items-center justify-between gap-x-5 gap-y-2 border-t border-[#252521]/15 bg-[#FFFCF6] px-3 py-2 text-xs text-[#55554E]">
        <span>{member ? "Green pins show listed venues. Outlined pins show the town only." : "Pins show towns. Sign in to see venue locations where available."}</span>
        <span>Data from <a href="https://tigerweb.geo.census.gov/tigerwebmain/TIGERweb_main.html" target="_blank" rel="noopener noreferrer" className="underline">U.S. Census</a> and <a href="https://catalog.data.gov/dataset/mar-address-points-wake-county-nc" target="_blank" rel="noopener noreferrer" className="underline">Wake County</a> (<a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener noreferrer" className="underline">CC BY 4.0</a>, coordinates converted)</span>
      </div>
    </div>
    {selected && <div className="mt-3 rounded-sm border border-[#07472B]/30 bg-[#FFFCF6] px-4 py-3">
      <h3 ref={panel} data-pin={selected.key} className="text-base font-bold text-[#07472B]" tabIndex={-1}>{selected.name}{selected.town ? " area" : ""}</h3>
      <OpportunityMapEntries items={selected.items} onViewDetails={onViewDetails} joinHref={joinHref} />
    </div>}
    {unmapped.length > 0 && <details className="mt-3 border border-[#252521]/15 bg-[#FFFCF6] px-4">
      <summary className="min-h-11 cursor-pointer content-center text-sm font-semibold text-[#07472B]">{unmapped.length} {unmapped.length === 1 ? "opportunity" : "opportunities"} outside the map or without a location</summary>
      <OpportunityMapEntries items={unmapped} onViewDetails={onViewDetails} joinHref={joinHref} />
    </details>}
    {pins.size === 0 && <p className="mt-2 text-sm text-[#55554E]">No map locations match these filters. <button onClick={onShowList} type="button" className="min-h-11 font-semibold text-[#07472B] underline">Show list</button></p>}
  </section>;
}
