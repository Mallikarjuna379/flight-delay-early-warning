"""Score a schedule using the saved JSON model. No flight history is needed at run time."""
import argparse
import json
from pathlib import Path
from src.risk import score_flight

if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('date','airline','origin','destination','departure'):
        parser.add_argument(field)
    parser.add_argument('miles',type=int)
    model = json.loads((Path(__file__).parent/'outputs/risk_model.json').read_text())
    try:
        probability = score_flight(model,**vars(parser.parse_args()))
    except ValueError as error:
        parser.error('Check the codes, ISO date, HH:MM and miles. '+str(error))
    print(f'Estimated risk of arriving at least 15 minutes late if completed: {probability:.1%}')
