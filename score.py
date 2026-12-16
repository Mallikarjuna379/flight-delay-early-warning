"""Score a schedule using the saved JSON model. No flight history is needed at run time."""
import argparse
import json
from pathlib import Path
from src.replay import review_flight

if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('date','airline','origin','destination','departure'):
        parser.add_argument(field)
    parser.add_argument('miles',type=int)
    parser.add_argument('--origin-counts',nargs=3,type=int,metavar=('SCHEDULED','LATE15','LATE30'))
    parser.add_argument('--carrier-counts',nargs=3,type=int,metavar=('SCHEDULED','LATE15','LATE30'))
    model = json.loads((Path(__file__).parent/'outputs/risk_model.json').read_text())
    update = json.loads((Path(__file__).parent/'outputs/update.json').read_text())
    try:
        probability = review_flight(model,update['coefficients'],**vars(parser.parse_args()))
    except ValueError as error:
        parser.error('Check the codes, ISO date, HH:MM and miles. '+str(error))
    print(f'Estimated risk of arriving at least 15 minutes late if completed: {probability:.1%}')
