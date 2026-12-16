"""Validate the 2015 flight files and build portable, non-pickled monthly partitions."""
from pathlib import Path
from collections import Counter
import hashlib
import json
import numpy as np
import pandas as pd

CLOCKS = ['scheduled_departure','departure_time','wheels_off','wheels_on',
          'scheduled_arrival','arrival_time']
CAUSES = ['air_system_delay','security_delay','airline_delay','late_aircraft_delay','weather_delay']
CODES = ['airline','origin_airport','destination_airport']
LABELS = ['tail_number','cancellation_reason']
KEY = ['year','month','day','airline','flight_number','origin_airport',
       'destination_airport','scheduled_departure']
MISSING = -32768
FIELDS = """year month day day_of_week airline flight_number tail_number origin_airport
destination_airport scheduled_departure departure_time departure_delay taxi_out wheels_off
scheduled_time elapsed_time air_time distance wheels_on taxi_in scheduled_arrival arrival_time
arrival_delay diverted cancelled cancellation_reason""".split() + CAUSES


def clock_minutes(series):
    """Convert local HHMM to minutes since midnight. Only 2400 can be hour 24."""
    valid = series.between(0,2359) & (series % 100 < 60)
    if not (series.isna() | valid | series.eq(2400)).all():
        raise ValueError('Invalid HHMM in ' + str(series.name))
    return ((series // 100) * 60 + series % 100) % 1440


def require(condition, message):
    """Stop rather than silently change the population when a source check fails."""
    if not condition:
        raise ValueError(message)


def dimensions(raw, clean, audit):
    """Check unique keys before joining names, then retain both compact lookup tables."""
    tables = []
    for name in ['airlines','airports']:
        table = pd.read_csv(raw / (name+'.csv'))
        table.columns = table.columns.str.lower()
        for col in table.select_dtypes(exclude='number'):
            table[col] = table[col].str.strip()
        require(table.iata_code.is_unique and table.iata_code.notna().all(), 'Lookup key collision')
        require(table.iata_code.str.fullmatch(r'[A-Z0-9]{2}' if name=='airlines' else r'[A-Z]{3}').all(), 'Code format')
        for col in table:
            values = table[col]
            audit.append([name,col,len(table),values.isna().sum(),values.nunique(),
                          values.min() if values.dtype.kind in 'if' else '',
                          values.max() if values.dtype.kind in 'if' else ''])
            if col in ['latitude','longitude']:
                bound = 90 if col=='latitude' else 180
                require(values.dropna().between(-bound,bound).all(), 'Coordinate range')
            else:
                require(values.notna().all() and values.ne('').all(), 'Missing lookup description')
        table.sort_values('iata_code').to_csv(clean/(name+'.csv'),index=False)
        tables.append(sorted(table.iata_code))
    return tables


def prepare(raw='data/raw', root='.', chunk_size=150000):
    """Read in bounded chunks, keep every schedule, and log exceptions before analysis."""
    raw, root = Path(raw), Path(root)
    out, clean = root/'outputs', root/'data/clean'
    for folder in (out, clean):
        folder.mkdir(parents=True, exist_ok=True)
    source = raw/'flights.zip' if (raw/'flights.zip').exists() else raw/'flights.csv'
    hashes = {}
    for path in [source,raw/'airlines.csv',raw/'airports.csv']:
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda:stream.read(1048576), b''):
                digest.update(block)
        hashes[path.name] = digest.hexdigest()
    (out/'input_hashes.json').write_text(json.dumps(hashes,indent=2))
    audit, counts = [], Counter()
    lines, ports = dimensions(raw,clean,audit)
    lookup = pd.read_csv(root/'reference/airport_ids.csv', dtype=str)
    require(lookup.airport_id.is_unique and lookup.iata.is_unique and
            set(lookup.iata) <= set(ports), 'Crosswalk must be one to one')
    mapping = dict(zip(lookup.airport_id,lookup.iata))
    codebooks = dict(zip(CODES,[lines,ports,ports]))
    (clean/'codebooks.json').write_text(json.dumps(codebooks))
    missing, unique, low, high = Counter(), {k:set() for k in FIELDS}, {}, {}
    nulls = []
    observed, october = set(), Counter()
    previous_month, parts, keys = 0, [], []
    clock_counts = Counter()
    def flush(month):
        """The business key includes the month, so this also checks chunk boundaries."""
        if not parts:
            return
        key_hash = np.concatenate(keys)
        require(len(np.unique(key_hash)) == len(key_hash),'Duplicate schedule key, inspect before continuing')
        packed = {k:np.concatenate([piece[k] for piece in parts]) for k in parts[0]}
        np.savez_compressed(clean/f'flights_{month:02}.npz',**packed)
        parts.clear()
        keys.clear()

    for chunk in pd.read_csv(source,chunksize=chunk_size,dtype={c.upper():str for c in CODES+LABELS}):
        chunk.columns = chunk.columns.str.lower()
        require(list(chunk)==FIELDS,'Unexpected flight schema')
        for col in FIELDS:
            series = chunk[col]
            missing[col] += int(series.isna().sum())
            distinct = series.dropna().unique()
            unique[col].update(distinct)
            if col not in CODES+LABELS and len(distinct):
                require(np.all(distinct % 1 == 0), 'Noninteger in '+col)
                low[col] = min(low.get(col,np.inf),distinct.min())
                high[col] = max(high.get(col,-np.inf),distinct.max())
        require(not chunk[KEY+['day_of_week','cancelled','diverted','distance','scheduled_arrival']].isna().any().any(),
                'Required field missing')
        dates = pd.to_datetime(chunk[['year','month','day']])
        require(chunk.year.eq(2015).all() and (dates.dt.weekday+1==chunk.day_of_week).all(),'Date mismatch')
        require(chunk.month.is_monotonic_increasing,'Sort input by month')
        require(chunk.cancelled.isin([0,1]).all() and chunk.diverted.isin([0,1]).all() and
                (chunk.diverted+chunk.cancelled<=1).all(),'Outcome flags')
        require(chunk.flight_number.between(1,9999).all() and (chunk.distance>0).all(),'Flight or distance')
        require(not (chunk[CAUSES+['taxi_out','taxi_in','scheduled_time','elapsed_time','air_time']]<0).any().any(),
                'Negative duration')
        require(chunk.tail_number.dropna().str.len().le(8).all(),'Tail code overflow')
        for col in ['air_time','scheduled_time','elapsed_time','taxi_in','taxi_out']:
            counts['zero_'+col] += int(chunk[col].eq(0).sum())
        cancelled, diverted = chunk.cancelled.eq(1), chunk.diverted.eq(1)
        completed = ~(cancelled|diverted) & chunk.arrival_delay.notna()
        delayed = completed & chunk.arrival_delay.ge(15)
        counts.update({'scheduled':len(chunk),'cancelled':int(cancelled.sum()),
                       'diverted':int(diverted.sum()),'completed':int(completed.sum()),
                       'delayed':int(delayed.sum()),'no_result':int((~(cancelled|diverted|completed)).sum()),
                       'cancelled_with_departure':int((cancelled & chunk.departure_time.notna()).sum()),
                       'tail_blank_completed':int((completed & chunk.tail_number.isna()).sum()),
                       'missing_scheduled_time_completed':int((completed & chunk.scheduled_time.isna()).sum())})
        state = np.select([cancelled,diverted,delayed,completed],['cancelled','diverted','delayed','under_15'],'unknown')
        nulls.append(chunk.isna().groupby(state).sum())
        require((chunk.cancellation_reason.notna()==cancelled).all() and
                set(chunk.cancellation_reason.dropna())<=set('ABCD'),'Reason code mismatch')
        require((chunk[CAUSES].notna().sum(axis=1)==delayed.astype(int)*5).all(),'Cause coverage')
        minutes = chunk[CAUSES].sum(axis=1,min_count=5)
        counts['cause_mismatch'] += int((delayed & minutes.ne(chunk.arrival_delay)).sum())
        for col in CLOCKS:
            clock_counts[col] += int(chunk[col].eq(2400).sum())
            chunk[col] = clock_minutes(chunk[col])
        for side in ['departure','arrival']:
            residual = (chunk[side+'_time']-chunk['scheduled_'+side]-chunk[side+'_delay'])%1440
            counts[side+'_clock_disagreement'] += int(residual.dropna().ne(0).sum())
        elapsed = chunk.taxi_in+chunk.taxi_out+chunk.air_time
        counts['duration_disagreement'] += int((elapsed-chunk.elapsed_time).dropna().ne(0).sum())
        residual = chunk.arrival_delay-chunk.departure_delay-chunk.elapsed_time+chunk.scheduled_time
        counts['delay_identity_disagreement'] += int(residual.dropna().ne(0).sum())
        for col in CODES:
            if col!='airline':
                numeric = chunk[col].str.fullmatch(r'\d{5}')
                require(numeric.eq(chunk.month.eq(10)).all(),'Unexpected ID period')
                counts['mapped_'+col] += int(numeric.sum())
                if numeric.any():
                    chunk.loc[numeric,col] = chunk.loc[numeric,col].map(mapping)
            # A unique codebook makes this a many-to-one dimension join without row expansion.
            chunk[col] = pd.Categorical(chunk[col],categories=codebooks[col]).codes
            require(chunk[col].min()>=0,'Unmatched '+col)
        require(chunk.origin_airport.ne(chunk.destination_airport).all(),'Identical endpoints')
        chunk['delayed'] = np.where(completed,delayed.astype(int),np.nan)
        chunk['day_of_year'] = dates.dt.dayofyear
        for month, group in chunk.groupby('month',sort=False):
            require(month>=previous_month,'Input is out of order')
            if month!=previous_month:
                flush(previous_month)
                previous_month = month
            keys.append(pd.util.hash_pandas_object(group[KEY],index=False).values)
            routes = group.groupby(['origin_airport','destination_airport','distance']).size().to_dict()
            if month==10:
                october.update(routes)
            else:
                observed.update(routes.keys())
            packed = {}
            for col in group:
                if col in LABELS:
                    packed[col] = group[col].fillna('').to_numpy(dtype='S8' if col=='tail_number' else 'S1')
                else:
                    values = group[col].fillna(MISSING)
                    require(values.min()>=MISSING and values.max()<32768,'Storage bounds')
                    packed[col] = values.to_numpy(dtype=np.int16)
            parts.append(packed)
    flush(previous_month)
    for col in FIELDS:
        audit.append(['flights',col,counts['scheduled'],missing[col],len(unique[col]),low.get(col,''),high.get(col,'')])
    pd.DataFrame(audit,columns=['file','column','rows','nulls','distinct','min','max']).to_csv(out/'column_audit.csv',index=False)
    pd.concat(nulls).groupby(level=0).sum().T.to_csv(out/'missing_by_status.csv',index_label='column')
    counts['october_route_exceptions'] = sum(n for route,n in october.items() if route not in observed)
    counts['october_ids'] = len((unique['origin_airport'] | unique['destination_airport']) & set(mapping))
    counts['duplicate_keys'] = 0
    counts.update({'midnight_'+col:n for col,n in clock_counts.items()})
    (out/'checks.json').write_text(json.dumps(dict(counts),indent=2,default=int))
    return dict(counts)


def read_month(month, root='.', columns=None, decode=True):
    """Load selected fields without executing pickle. Decode only when names are needed."""
    folder = Path(root)/'data/clean'
    with np.load(folder/f'flights_{month:02}.npz',allow_pickle=False) as file:
        frame = pd.DataFrame({k:file[k] for k in (columns or file.files)})
    books = json.loads((folder/'codebooks.json').read_text())
    for col in frame:
        if col in LABELS:
            frame[col] = frame[col].str.decode('ascii').replace('',np.nan)
        elif col in CODES and decode:
            frame[col] = pd.Categorical.from_codes(frame[col],books[col])
        elif frame[col].min()==MISSING:
            frame[col] = frame[col].astype('float32').replace(MISSING,np.nan)
    return frame
