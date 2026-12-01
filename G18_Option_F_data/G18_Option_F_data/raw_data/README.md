# Hostel Wi-Fi vs Cellular: Measuring Signal, Latency and Speed Along a Hostel Route

**Group:** TwinTech  
**Course:** CS4473 – Mobile Computing  
**Project:** Option F – Mobile Network Measurement

## Overview

This project investigates and compares hostel Wi-Fi and cellular network performance under different network conditions and time periods.

We developed an Android application called **NetProbe** to collect real-world network measurements while walking along a predefined route through our hostel.

The application records signal strength, HTTP latency, download speed, network connectivity and recovery time at eight checkpoints. Measurements are collected using three Samsung smartphones representing flagship, mid-range and budget device categories.

The study evaluates how network performance changes between quiet daytime periods and busy nighttime periods.

## Objectives

- Compare Wi-Fi and cellular signal strength.
- Measure network latency and download speed.
- Identify weak network coverage areas along the hostel route.
- Investigate how network performance changes during peak and off-peak periods.
- Examine the relationship between signal strength and network performance.
- Compare network performance across different smartphone categories.
- Measure connection recovery time after network interruptions.

## Technologies Used

| Component | Technology |
|---|---|
| Android Application | Kotlin |
| Mobile Platform | Android 12+ |
| Network Measurement | HTTP HEAD and GET requests |
| Probe Server | Python HTTP Server |
| Server Connectivity | Cloudflare Tunnel |
| Data Storage | CSV |
| Data Analysis | Python, Pandas, Matplotlib |
| Version Control | Git and GitHub |

## Hardware and Devices

Three Samsung smartphones were used during the experiment.

| Device | Category | Android Version | Network Operator |
|---|---|---|---|
| Samsung Galaxy S25 Ultra | Flagship | Android 16 | Mobitel |
| Samsung Galaxy A36 | Mid-range | Android 16 | Dialog |
| Samsung Galaxy A15 | Budget | Android 15 | Mobitel |

## Experimental Setup

The experiment was conducted over three days using two network types:

- Wi-Fi
- Cellular (4G/5G)

Two testing periods were considered:

| Period | Time |
|---|---|
| Off-peak | 10:00 AM – 12:00 PM |
| Peak | 8:00 PM – 11:00 PM |

The experiment followed a counterbalanced schedule, alternating the order of Wi-Fi and cellular testing between sessions and days.

### Hostel Route

Measurements were collected at eight checkpoints:

1. Own Room
2. Corridor Middle
3. Corridor End
4. Stairwell
5. Another Floor
6. Common Room
7. Entrance
8. Outside (approximately 30 metres)

Approximately 45 seconds were spent at each checkpoint.

The three smartphones were carried together to maintain consistent environmental conditions.

## NetProbe Android Application

The Android application collects network measurements every five seconds using a foreground service.

### Measurements Collected

**Wi-Fi measurements**
- Received Signal Strength Indicator (RSSI)
- Wi-Fi frequency band
- Connection status

**Cellular measurements**
- LTE RSRP
- RSRQ
- SINR
- NR SS-RSRP
- Network technology (4G, 4G+ and 5G NSA)

**Network performance**
- HTTP latency
- Download speed
- Download duration
- Connection failures
- Network interruptions
- Reconnection and recovery time

**Location information**
- Checkpoint identification
- GPS coordinates
- Timestamp

### Network Probing

Each measurement cycle performs:

- Three HTTP HEAD requests, using the median latency.
- One 1 MiB HTTP GET request to calculate download throughput.

The application binds network requests to the selected network to ensure that measurements are collected using the intended Wi-Fi or cellular connection.

When a network connection is lost, the application retries the connection and records its recovery time.

## Probe Server

A Python HTTP server running on a laptop receives network measurement requests.

A Cloudflare Tunnel provides access to the server from both Wi-Fi and cellular networks.

The server records incoming HTTP requests and provides an additional source for verifying the measurements collected by the Android application.

## Data Collection

The experiment produced:

- 12 network testing walks.
- 3 testing days.
- 3 smartphone devices.
- 2 network types.
- 2 testing periods.
- 8 route checkpoints.
- 36 individual walk log files.
- 3,983 samples in the reported condition-level analysis.

The Android application exports measurement records as CSV files. The probe server also maintains request logs for cross-checking.

## Data Analysis

Python scripts are used to process and analyse the collected CSV files.

The analysis includes:

- Signal strength comparison.
- Latency distribution analysis.
- Download speed comparison.
- Checkpoint-based network performance analysis.
- Weak coverage area identification.
- Signal strength versus download speed correlation.
- Smartphone performance comparison.
- Network drop and recovery time analysis.

### Key Findings

The experimental results showed:

| Condition | Median Download Speed | Median Latency |
|---|---:|---:|
| Wi-Fi Off-peak | 44.1 Mbps | 34 ms |
| Wi-Fi Peak | 3.5 Mbps | 193 ms |
| Cellular Off-peak | 21.7 Mbps | 50 ms |
| Cellular Peak | 15.2 Mbps | 61 ms |

Key observations:

- Wi-Fi provided better download speeds during off-peak periods.
- Wi-Fi performance decreased significantly during peak hours.
- Cellular performance remained comparatively stable throughout the testing periods.
- The stairwell and outside areas were identified as Wi-Fi weak spots.
- Signal strength alone was not a reliable indicator of Wi-Fi performance during peak hours.
- The budget smartphone generally recorded weaker Wi-Fi signal strength and lower download speeds.

## Repository Structure

```text
TwinTech/
│
├── android-app/
│   └── NetProbe Android application
│
├── probe-server/
│   └── Python probe server
│
├── raw_data/
│   ├── walks/
│   │   └── Individual walk CSV files
│   │
│   └── server_log.csv
│
├── analysis/
│   ├── analyze.py
│   └── Analysis scripts
│
├── README.md
└── .gitignore
```

*Note: Directory names should be adjusted to match the actual repository structure.*

## Running the Analysis

### Requirements

- Python 3.10 or later
- Pandas
- NumPy
- Matplotlib

### Install Dependencies

```bash
pip install pandas numpy matplotlib
```

### Run Analysis

```bash
cd analysis
python analyze.py
```

The analysis processes the collected network measurement data and generates the corresponding statistical summaries, comparison tables and visualizations.

## Limitations

- The experiment was conducted along one hostel route.
- Only three Samsung smartphones were evaluated.
- The experiment included three repetitions per condition.
- Nighttime network performance can vary depending on the number of connected users.
- Indoor GPS accuracy was limited, so checkpoint identification was used as the primary location reference.
- The 1 MiB download measurement can underestimate the performance of very fast connections because of TCP slow start.

## Contributors

**Gunarathna M.N.S. (220187A)**
- Android application development.
- Probe server implementation.
- Network tunnel configuration.
- Network testing and report contributions.

**Epa W.P.T. (220157H)**
- Route and checkpoint design.
- Smartphone testing.
- Data collection.
- Data analysis, tables and figures.

## AI Usage Attribution

AI tools were used to assist with parts of the Kotlin application and Python analysis scripts. The research design, field testing, data collection, analysis and report preparation were carried out by the project members.

## Repository

GitHub: https://github.com/NesanduGMS/TwinTech