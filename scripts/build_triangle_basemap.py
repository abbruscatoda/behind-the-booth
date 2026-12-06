"""Refresh the small, local Opportunity Map from U.S. Census TIGERweb."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

ROOT = 'https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb'
BOUNDS = [-79.42, 35.38, -78.14, 36.28]


def features(layer, *, where='1=1', fields='', geometry=True):
    query = urlencode({
        'f': 'geojson', 'where': where, 'geometryType': 'esriGeometryEnvelope',
        'geometry': ','.join(map(str, BOUNDS)), 'inSR': 4326, 'outSR': 4326,
        'outFields': fields, 'returnGeometry': str(geometry).lower(),
        'geometryPrecision': 4, 'maxAllowableOffset': 0.00018,
    })
    with urlopen(f'{ROOT}/{layer}/query?{query}', timeout=35) as response:
        result = json.load(response)
    if result.get('exceededTransferLimit') or not result.get('features'):
        raise ValueError(f'TIGERweb returned incomplete data for {layer}.')
    return result['features']


def shapes(layer, geometry_type, where='1=1'):
    coordinates = []
    for feature in features(layer, where=where):
        geometry = feature['geometry']
        if geometry['type'] == geometry_type:
            coordinates.append(geometry['coordinates'])
        elif geometry['type'] == f'Multi{geometry_type}':
            coordinates.extend(geometry['coordinates'])
        else:
            raise ValueError(f'Unexpected geometry for {layer}.')
    return {'type': f'Multi{geometry_type}', 'coordinates': coordinates}


def places(layer):
    return {
        props['BASENAME']: [round(float(props['INTPTLAT']), 4), round(float(props['INTPTLON']), 4)]
        for feature in features(layer, where="STATE='37'", fields='BASENAME,INTPTLAT,INTPTLON', geometry=False)
        if (props := feature['properties'])['BASENAME']
    }


if __name__ == '__main__':
    with ThreadPoolExecutor(max_workers=5) as pool:
        primary = pool.submit(shapes, 'Transportation/MapServer/2', 'LineString')
        secondary = pool.submit(shapes, 'Transportation/MapServer/4', 'LineString')
        water = pool.submit(shapes, 'Hydro/MapServer/1', 'Polygon', 'AREAWATER > 700000')
        towns = pool.submit(places, 'Places_CouSub_ConCity_SubMCD/MapServer/4')
        other_places = pool.submit(places, 'Places_CouSub_ConCity_SubMCD/MapServer/5')
    data = {
        'bounds': [[BOUNDS[1], BOUNDS[0]], [BOUNDS[3], BOUNDS[2]]],
        'layers': {'water': water.result(), 'secondary': secondary.result(), 'primary': primary.result()},
        'places': dict(sorted({**other_places.result(), **towns.result()}.items())),
    }
    target = Path(__file__).resolve().parents[1] / 'src/lib/triangleBasemap.json'
    target.write_text(json.dumps(data, separators=(',', ':')) + '\n')
