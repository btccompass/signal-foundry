# Setup: about 10 minutes, no coding

You need a free GitHub account. The page and data will be public, because free GitHub hosting requires it.

## 1. Make the project
1. On github.com, click **+** (top right), then **New repository**.
2. For **Owner**, choose your organisation (such as btccompass) if you don't want your username in the link.
3. Name it `signal-foundry`, choose **Public**, and click **Create repository**.

## 2. Upload the files
1. Unzip the download on your computer and open the `signal-foundry` folder.
2. On the new GitHub page, click **uploading an existing file**.
3. Select everything inside the folder, including `.github`, and drag it in. On a Mac, press Cmd+Shift+. first to show `.github`.
4. Wait for the uploads to finish, then click **Commit changes**.
5. Check that `.github` is in the file list. If it's missing: **Add file**, **Create new file**, name it `.github/workflows/daily.yml`, and paste in the contents of that file.

## 3. Turn on the daily run
1. Open **Settings**, **Actions**, **General**. Under **Workflow permissions**, choose **Read and write permissions**, then **Save**. If it's greyed out, change it in the organisation's settings first.
2. Open the **Actions** tab. If asked, click the button to enable workflows.
3. Click **Daily intelligence**, **Run workflow**, then the green **Run workflow** button.
4. Wait about two minutes for a green tick. Click the run to see which sources worked.

It then runs by itself each day just after 00:23 UTC (7:23 pm in Toronto in winter). GitHub sometimes starts late.

## 4. Turn on the web page
1. Open **Settings**, **Pages**.
2. Under **Branch**, choose **main** and **/ (root)**, then **Save**.
3. After a minute or two the link appears at the top of that page.

## If something goes wrong
- **Red cross on the run:** click it, open the failed step and copy the last lines to Claude.
- **One source failed:** the rest still works. The page lists what is missing and lowers its confidence.
- **No charts on the page:** scroll to **System check** and click **Test my connections**.
