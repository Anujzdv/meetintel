# Original single-user demo

This repository keeps its earlier Streamlit interface in app.py. Its workflow and screenshots are a key-free, fictional demo; they do not use the MeetIntel API.

~~~
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
streamlit run app.py
~~~

The API-key-enabled legacy transcription and summarization behavior is separate from the MeetIntel workspace UI in the root README.

## Original interface screenshots

![Original recording upload page](screenshots/workspace-crop-v2.png)

![Original simulated workflow](screenshots/workflow-crop-v2.png)

![Original sample meeting and chat](screenshots/notes-and-chat-crop-v2.png)
