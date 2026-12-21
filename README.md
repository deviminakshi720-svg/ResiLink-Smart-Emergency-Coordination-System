**ResiLink – Smart Emergency Coordination System**

**About the Project**
ResiLink is a web-based emergency coordination system developed to help people find nearby emergency services during critical situations. 
It allows users to send an SOS request with their current location and view nearby hospitals, ambulances, police stations, and fire services.
The main aim of this project is to make emergency assistance easier to access through a simple and user-friendly platform.

**Features**
- **Emergency SOS:** Send an emergency request with your current GPS location.
- **Guest SOS:** Request emergency assistance without creating an account.
- **User Authentication:** Register and log in securely.
- **Location Tracking:** Get your current location using browser GPS.
- **Nearby Emergency Services:** Find relevant services within a 10 km radius.
- **Interactive Map:** View your location and nearby services on a map.
- **Estimated Travel Time:** View approximate travel time to nearby services.
- **Emergency Categories:** Medical, Police, Fire, Accident, and Other.
- **Admin Panel:** Manage emergency coordination through the admin section.
- **Database Management:** Store user details, emergency requests, and service information.

**Technologies Used**
 Python 
 Flask 
 SQLite 
 HTML 
 CSS 
 JavaScript 
 Leaflet.js 
 OpenStreetMap 

**Project Structure**

ResiLink/
│
├── app.py
├── backend.py
├── view_database.py
├── resilink.db
│
├── templates/
│   ├── base.html
│   ├── index.html
│   ├── login.html
│   ├── register.html
│   ├── dashboard.html
│   └── error.html
│
├── static/
│   └── style.css
│
└── README.md


**How It Works**

1. Open the ResiLink website.
2. Register or continue using the Guest SOS option.
3. Allow location access in your browser.
4. Select the type of emergency.
5. Press the SOS button to submit your request.
6. View nearby emergency services on the map.

**Database**

ResiLink uses SQLite to store and manage the application data.
The database includes information related to:

- Users
- Emergency services
- Emergency requests
- Service alerts

**Project Purpose**

This project was developed as part of an academic project to understand how web technologies, location-based services, 
and database management can be used to build an emergency coordination platform.
