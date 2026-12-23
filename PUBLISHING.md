# Publishing PTZ Color Match

You need a free GitHub account and [GitHub Desktop](https://desktop.github.com).

## First time

1. Unzip the project and put the `ptz-color-match` folder somewhere permanent, such as Documents.
2. In GitHub Desktop choose **File, Add Local Repository** and pick that folder. When it says the folder is not a repository, click **create a repository**, then **Create Repository**.
3. Click **Publish repository**. **Untick "Keep this code private"**: the app can only find updates in a public repository.
4. Click **View on GitHub**, then open the **Actions** tab. If GitHub asks, enable workflows. A test build starts by itself.

## Publish a version

1. On GitHub open **Actions**, then **Mac app** in the list on the left.
2. Click **Run workflow**, type a version such as `1.0.0`, and click the green **Run workflow** button.
3. Wait for every step to turn green. The version then appears under **Releases** with both downloads.

If any test fails, nothing is published.

## Send out an update

1. Open the new and the old `ptz-color-match` folders side by side in Finder. Press Command-Shift-Period in both to show hidden files. Select everything **inside** the new folder, drag it into the old one, and choose **Replace**. Do not replace the outer folder itself: the old one holds a hidden `.git` folder with the project's history.
2. In GitHub Desktop write a short summary, click **Commit to main**, then **Push origin**.
3. Publish a version as above, with a higher number: `1.0.1` for fixes, `1.1.0` for new features.

Installed apps offer the new version the next time they open, or within a day if they stay open.

To describe what is new, open the release on GitHub, click the pencil, and edit the text. The app's **What's new** button leads there.

## If something goes wrong

- **Red X in Actions**: click it, then the failed step, to see the error.
- **"Use a higher number"**: that version, or a later one, is already published.
- **The publish step says "Resource not accessible"**: an organization may restrict this. In the repository open Settings, Actions, General, and allow read and write under Workflow permissions.
- **Apps do not see an update**: check that the repository is public and that the release is marked Latest.
- **A bad version went out**: publish a fixed one with a higher number. Apps never go back to a lower number.

## Keep in mind

- Anyone who can publish releases in this repository can update every installed app. Turn on two-factor authentication and give write access only to people you trust.
- Do not rename or move the repository after people have installed the app. Installed copies only accept updates from the name they were built with, so everyone would have to download the next version by hand once.
- The app is not notarized by Apple, so new users see a warning the first time. That needs a paid Apple Developer account.
