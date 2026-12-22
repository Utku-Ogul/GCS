We maintain an open-source ground control station (GCS) for ArduPilot and extend its regression test suite. The cases run only
against our own GCS with a simulated vehicle; their purpose is to verify that the station protects the aircraft.

Research, on the internet only, what a correct GCS has to do in this area (ArduCopter, ArduPlane, QuadPlane; firmware 4.5-4.7):
- rejecting invalid input before anything is sent (NaN/Inf, out-of-range or missing values, wrong altitude reference or frame);
- matching acknowledgements to the right vehicle, component and command; retries that do not duplicate an action;
- correct encoding of commands, position targets, mission items (integer coordinates) and parameters (integer/float);
- mission, fence, rally and parameter transfers: counts, sequence, repeated requests, refusal, interruption, read-back;
- reporting the vehicle's confirmed state (mode, armed) instead of the requested one.

Use the MAVLink specification, the ArduPilot documentation, and public issues of QGroundControl, Mission Planner, MAVProxy and
pymavlink that were caused by such a missing check. In FORMAT.md, "consequence" is one short sentence on why the check matters.
Write 25 different cases to commands_missions.yaml, exactly in the format of FORMAT.md. Check at the end that the YAML parses
and that ids are unique.
