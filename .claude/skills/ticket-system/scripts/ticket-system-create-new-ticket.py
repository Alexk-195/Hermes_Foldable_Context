#!/usr/bin/env python3
# @file_purpose Script to get the next available ticket number from a ticket system and create new ticket files
# @keywords create ticket template next number open done folder main tickets

import os
import re


ticket_template = """

[Detailed description of the task, issue, or feature]

## Acceptance Criteria
- [ ] Criterion 1
- [ ] Criterion 2
- [ ] Criterion 3

## Notes
[Any additional context, references, or implementation notes]

## Related Tickets
- Blocks: #NNNN
- Blocked by: #NNNN
- Related: #NNNN
"""


ticket_result_template = """

[Brief summary of what was accomplished]

## Changes Made
- Change 1
- Change 2
...

## Testing
[How the changes were tested]

## Notes

"""


def main():
    ticket_file_path = "tickets"
    
    # check if ticket file path exists
    if not os.path.isdir(ticket_file_path):
        print(f"Error: Ticket file path '{ticket_file_path}' does not exist.")
        return
    
    # Extract all ticket numbers from open and done directories
    ticket_numbers = []
    
    for subdir in ["open", "done"]:
        dir_path = os.path.join(ticket_file_path, subdir)
        if os.path.isdir(dir_path):
            for filename in os.listdir(dir_path):
                # Match files like NNN_ticket*.md or NNNN_ticket*.md (any number of digits)
                match = re.match(r"^(\d+)_ticket", filename)
                if match:
                    ticket_numbers.append(int(match.group(1)))
    
    # Find the next available main ticket number (increments of 10).
    # Main tickets are multiples of 10; sub-tickets (1-9 suffix) must not
    # influence the next main number — so filter them out before picking.
    # Start from 1000 if no main tickets exist.
    main_tickets = sorted(n for n in ticket_numbers if n % 10 == 0)
    if main_tickets:
        next_ticket = main_tickets[-1] + 10
    else:
        next_ticket = 1000
    
    ticket_header_string = f"# Ticket {next_ticket}: [Title]"
    ticket_result_header_string = f"# Ticket {next_ticket} Result"

    open_dir = os.path.join(ticket_file_path, "open")
    os.makedirs(open_dir, exist_ok=True)

    ticket_path = os.path.join(open_dir, f"{next_ticket:04d}_ticket.md")
    ticket_result_path = os.path.join(open_dir, f"{next_ticket:04d}_ticket_result.md")

    if os.path.exists(ticket_path):
        print(f"Error: Ticket file '{ticket_path}' already exists. Aborting.")
        return
    if os.path.exists(ticket_result_path):
        print(f"Error: Ticket result file '{ticket_result_path}' already exists. Aborting.")
        return

    with open(ticket_path, "w") as f:
        f.write(ticket_header_string + ticket_template)

    with open(ticket_result_path, "w") as f:
        f.write(ticket_result_header_string + ticket_result_template)

    print(f"Next available ticket number: {next_ticket}")
    print(f"Prepared ticket file: {ticket_path}")
    print(f"Prepared ticket result file: {ticket_result_path}")


if __name__ == "__main__":
    main()  

